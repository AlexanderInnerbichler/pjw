"""Where rows come from: the board, or a file.

Both push `("line", str)` and `("status", str)` onto the same queue, so the
window cannot tell them apart. That is the whole design: replay is not a second
rendering path that has to be kept in step with the live one, it is the same
path fed from somewhere else. A bug visible in replay is a bug that is really
there.
"""
from __future__ import annotations

import queue
import threading
import time
from pathlib import Path

try:
    import serial
    from serial.tools import list_ports
except ImportError:                                      # pragma: no cover
    raise SystemExit("pyserial missing - run with the model-zoo venv python")

#: Emitted between rows in replay when a capture has no usable loop time.
DEFAULT_PERIOD_S = 0.066


def find_vcp() -> str | None:
    for p in list_ports.comports():
        d = (p.description or "") + (p.manufacturer or "")
        if "STLink" in d or "ST-LINK" in d or "STMicro" in d:
            return p.device
    return None


class Source:
    """Common shape. `kind` drives the colour and wording in the header."""

    kind = "none"
    label = ""

    def start(self, q: queue.Queue) -> None: ...
    def stop(self) -> None: ...


class SerialSource(Source):
    """The board. Reconnects on its own when it is reset or re-plugged."""

    kind = "live"

    def __init__(self, port: str | None, baud: int):
        self.port = port
        self.baud = baud
        self.label = port or "auto"
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self, q: queue.Queue) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, args=(q,), daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            # The port must actually be closed before replay hands it back, or
            # `pjw capture` still fails with "Zugriff verweigert".
            self._thread.join(timeout=2.0)
            self._thread = None

    def _run(self, q: queue.Queue) -> None:
        while not self._stop.is_set():
            port = self.port or find_vcp()
            if not port:
                q.put(("status", "no ST-LINK VCP - is the board plugged in?"))
                self._stop.wait(1.5)
                continue
            try:
                with serial.Serial(port, self.baud, timeout=1) as ser:
                    self.label = port
                    q.put(("status", f"{port} @{self.baud}"))
                    while not self._stop.is_set():
                        raw = ser.readline()
                        if raw:
                            q.put(("line",
                                   raw.decode("ascii", errors="replace").strip()))
            except Exception as e:                       # noqa: BLE001
                q.put(("status", f"{type(e).__name__}: {e}"))
                self._stop.wait(1.5)


class ReplaySource(Source):
    """A recorded capture, played back at a chosen speed.

    Emits the raw text of each row rather than the parsed row, so it enters the
    window through exactly the same door as a serial line - including the
    header, so the replayed stream is self-describing in the same way."""

    kind = "replay"
    SPEEDS = (1, 4, 16, 0)                   # 0 = as fast as the UI will drain

    def __init__(self, path: Path):
        self.path = Path(path)
        self.label = self.path.stem
        self.lines: list[str] = [
            ln.strip() for ln in
            self.path.read_text(errors="replace").splitlines() if ln.strip()]
        self.header = next((ln for ln in self.lines if ln.startswith("frame")), None)
        self.body = [ln for ln in self.lines if not ln.startswith("frame")]

        self.speed = 4
        self.pos = 0
        self._stop = threading.Event()
        self._playing = threading.Event()
        self._thread: threading.Thread | None = None
        self._q: queue.Queue | None = None

    # --- transport --------------------------------------------------------
    @property
    def total(self) -> int:
        return len(self.body)

    def play(self) -> None:
        # Pressing play at the end replays from the start, rather than looking
        # broken. Reaching the end is the normal way a replay finishes.
        if self.pos >= self.total:
            self.pos = 0
        self._playing.set()

    def pause(self) -> None:
        self._playing.clear()

    @property
    def playing(self) -> bool:
        return self._playing.is_set()

    def seek(self, index: int) -> None:
        self.pos = max(0, min(index, self.total))

    def step(self) -> None:
        """One row, paused. For walking through the interesting part."""
        self._playing.clear()
        if self._q and self.pos < self.total:
            self._q.put(("line", self.body[self.pos]))
            self.pos += 1

    # --- Source -----------------------------------------------------------
    def start(self, q: queue.Queue) -> None:
        self._q = q
        self._stop.clear()
        if self.header:
            q.put(("line", self.header))
        q.put(("status", f"{self.path.name}  {self.total} rows"))
        self._playing.set()
        self._thread = threading.Thread(target=self._run, args=(q,), daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._playing.set()                  # release the wait so it can exit
        if self._thread:
            self._thread.join(timeout=1.0)
            self._thread = None

    def _period(self, line: str) -> float:
        """Replay at the cadence the board actually ran at.

        Taken from the row's own loop_us, so a capture that stuttered stutters
        the same way. Celebration frames are capped: honouring a 900 ms row
        would freeze playback for most of a second for no information."""
        try:
            parts = line.split(",")
            loop_us = int(parts[6]) if len(parts) > 6 else 0
        except ValueError:
            return DEFAULT_PERIOD_S
        secs = (loop_us or DEFAULT_PERIOD_S * 1e6) / 1e6
        return min(secs, 0.25)

    def _run(self, q: queue.Queue) -> None:
        while not self._stop.is_set():
            if not self._playing.wait(timeout=0.1):
                continue
            if self.pos >= self.total:
                self._playing.clear()
                q.put(("status", f"{self.path.name}  end"))
                continue
            line = self.body[self.pos]
            self.pos += 1
            q.put(("line", line))
            if self.speed:
                self._stop.wait(self._period(line) / self.speed)
            elif self.pos % 200 == 0:
                # Unthrottled, but yield often enough that the UI still paints
                # and the queue cannot run away from the drain.
                self._stop.wait(0.01)
