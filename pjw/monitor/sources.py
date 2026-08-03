"""Where live rows come from.

Only the board. A recorded capture is not a source - it is a finite array that
`State.load_file` reads in one go, with a cursor moved through it, because
re-streaming a file line by line to reach frame 400 is an absurd way to seek.
That is also why stopping this source is all "go offline" needs to mean.
"""
from __future__ import annotations

import queue
import threading

from ..capture import find_port          # one implementation, not two

try:
    import serial
except ImportError:                                      # pragma: no cover
    raise SystemExit("pyserial missing - run with the model-zoo venv python")


class SerialSource:
    """The board. Reconnects on its own when it is reset or re-plugged.

    There is no `Source` base class any more. There was one, so that replay
    could pretend to be a source; replay is now a cursor over an array and this
    is the only thing left that streams. An abstract base with one
    implementation and no second caller is a shape, not a design."""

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
            # Joined, not just flagged: going offline has to actually close the
            # port, or `pjw capture` still fails with "Zugriff verweigert".
            self._thread.join(timeout=2.0)
            self._thread = None

    def _run(self, q: queue.Queue) -> None:
        while not self._stop.is_set():
            port = self.port or find_port()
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
