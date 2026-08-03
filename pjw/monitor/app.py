"""The window: pinned header, tabs, timeline, pinned footer.

THE FIXED CHROME IS PACKED BEFORE THE NOTEBOOK. That is the fix for the bug
that started this rewrite: the old layout packed the expanding content first,
so when the window was smaller than the content - which it was, by 130 px, at
the default geometry - pack gave the table everything and the button bar one
pixel. "Start experiment" was not missing; it was crushed to invisibility.
Packing the chrome first means the notebook absorbs any shortfall, which it
can, because a chart simply gets shorter. A test measures it.

Three modes, and the window always says which one it is in:

    LIVE     streaming from the board, serial port held
    OFFLINE  stopped, port released, rows kept on screen
    FILE     a capture loaded from disk

Only the serial source is a "source". A file is not streamed - it is read in
one go and walked with a cursor, which is what makes scrubbing instant.
"""
from __future__ import annotations

import argparse
import queue
import time
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, simpledialog, ttk

from .. import config, provenance, report
from . import recorder, sources, theme as th
from .header import HeaderBar
from .panels.compare import ComparePanel
from .panels.confusion import ConfusionPanel
from .panels.emotion import EmotionPanel
from .panels.library import LibraryPanel
from .panels.live import LivePanel
from .panels.spins import SpinsPanel
from .panels.timing import TimingPanel
from .recorder import Recorder
from .state import FILE, LIVE, OFFLINE, State
from .timeline import Timeline

#: Fallback only. The real answers come from `config.load()`, which resolves
#: them from pjw.toml, PJW_* environment variables or discovery - so that this
#: package can live in its own repository, where guessing a path relative to
#: this file lands nowhere near the firmware.
REPO = Path(__file__).resolve().parents[3]
DATA_DIR = REPO / "docs" / "data"

#: Window geometry, per user rather than per checkout. It was written beside
#: the source and promptly committed, which is not where machine-specific
#: state belongs.
PREFS = Path.home() / ".pjw-monitor.json"

#: Redraw rate. Rows arrive at ~15 Hz and redrawing per row was both visibly
#: flickery and wasteful; the eye cannot use more than this.
REFRESH_MS = 160


class Monitor(tk.Tk):
    def __init__(self, port: str | None, baud: int,
                 replay: Path | None = None, autostart: bool = True):
        super().__init__()
        th.dpi_aware()
        self.title("PJW Monitor - STM32N6570-DK FER telemetry")
        self.configure(bg=th.BG)
        self.geometry("1060x820")

        self.q: queue.Queue = queue.Queue()
        self.state = State()
        self.source: sources.SerialSource | None = None
        self.serial = sources.SerialSource(port, baud)
        self.status_text = ""

        # Resolved once: provenance needs the signed image, and discovery walks
        # the filesystem. Failing here must not stop the window opening.
        try:
            self.paths = config.load(REPO)
        except Exception:                                # noqa: BLE001
            self.paths = None

        # Resolved, not assumed: in a standalone repository there is no
        # ../../docs/data relative to this file.
        self.data_dir = getattr(self.paths, "data", None) or DATA_DIR
        self.rec = Recorder(self.data_dir)

        th.apply_ttk(self)
        self._build()
        self._bind_keys()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        if autostart:
            self._load_prefs()
            if replay:
                self.load_file(replay)
            else:
                self.go_live()
            self._last_tick = time.monotonic()
            self.after(80, self._pump)
            self.after(REFRESH_MS, self._tick)

    # ------------------------------------------------------------------ UI
    def _build(self) -> None:
        colours = report.EMO_COLOURS

        self.header = HeaderBar(self)
        self.header.pack(side="top", fill="x", padx=th.S4, pady=(th.S3, th.S2))

        # --- fixed chrome claims its space before the tabs do -------------
        self._build_footer()
        self.timeline = Timeline(self, on_change=self._on_scrub,
                                 on_segment=self.send_segment)
        self.timeline.pack(side="bottom", fill="x", padx=th.S3, pady=(0, th.S1))
        self.timeline.attach(self.state)

        nb = ttk.Notebook(self, style="T.TNotebook")
        nb.pack(side="top", fill="both", expand=True, padx=th.S3, pady=(th.S2, 0))
        self.nb = nb

        self.live = LivePanel(nb, colours)
        self.emotion = EmotionPanel(nb, colours)
        self.confusion = ConfusionPanel(nb, colours)
        self.spins = SpinsPanel(nb, colours)
        self.timing = TimingPanel(nb)
        self.library = LibraryPanel(nb, self.data_dir, self.load_file,
                                    self._send_to_slot)
        self.compare = ComparePanel(nb, colours, self.data_dir)
        for panel, name in ((self.live, "Live"), (self.emotion, "Emotion"),
                            (self.confusion, "Confusion"),
                            (self.spins, "Spins"),
                            (self.timing, "Timing"), (self.library, "Library"),
                            (self.compare, "Compare")):
            nb.add(panel, text=name)

        # Minimum size that still shows the chrome plus a usable tab, so the
        # crushed-footer failure cannot be recreated by dragging.
        self.update_idletasks()
        self.minsize(960, self.header.winfo_reqheight()
                     + self.footer.winfo_reqheight()
                     + self.timeline.winfo_reqheight() + 300)

    def _build_footer(self) -> None:
        self.footer = tk.Frame(self, bg=th.BG)
        self.footer.pack(side="bottom", fill="x", padx=th.S4,
                         pady=(th.S2, th.S3))

        self.btn_live = th.button(self.footer, "● Go Live", self.toggle_live,
                                  th.LIVE)
        self.btn_live.pack(side="left")
        th.button(self.footer, "⏏ Load file…", self.pick_file
                  ).pack(side="left", padx=(th.S2, 0))
        self.btn_rec = th.button(self.footer, "● Record", self.toggle_record,
                                 th.BAD)
        self.btn_rec.pack(side="left", padx=(th.S2, 0))
        self.btn_mark = th.button(self.footer, "⚑ Mark", self.add_marker)
        self.btn_mark.pack(side="left", padx=(th.S1, 0))

        th.caption(self.footer, "stop after").pack(side="left", padx=(th.S3, th.S1))
        self.dur_var = tk.StringVar(value="0")
        tk.Spinbox(self.footer, from_=0, to=600, increment=30, width=4,
                   textvariable=self.dur_var, bg=th.CARD_HI, fg=th.FG,
                   buttonbackground=th.CARD_HI, font=th.F_MONO,
                   relief="flat", justify="right",
                   highlightthickness=0).pack(side="left")
        th.caption(self.footer, "s  (0 = manual)").pack(side="left", padx=(2, 0))

        th.button(self.footer, "Reset", self.reset
                  ).pack(side="left", padx=(th.S3, 0))
        th.button(self.footer, "⧉ Shot", self.screenshot
                  ).pack(side="left", padx=(th.S1, 0))
        self.lbl_rec = tk.Label(self.footer, text="", bg=th.BG, fg=th.DIM,
                                font=th.F_MONO)
        self.lbl_rec.pack(side="right")

    def _bind_keys(self) -> None:
        """Shortcuts. Bound on the root, skipped while typing in a field."""
        def guard(fn):
            def handler(event):
                if isinstance(event.widget, (tk.Entry, tk.Spinbox, ttk.Entry)):
                    return None
                fn()
                return "break"
            return handler

        self.bind("<space>", guard(self.timeline.toggle_play))
        self.bind("<Left>", guard(lambda: self.timeline.step(-1)))
        self.bind("<Right>", guard(lambda: self.timeline.step(1)))
        self.bind("<Prior>", guard(lambda: self.timeline.step(-50)))
        self.bind("<Next>", guard(lambda: self.timeline.step(50)))
        self.bind("<Home>", guard(lambda: self.state.seek(0)))
        self.bind("<End>", guard(self.timeline.follow))
        self.bind("<l>", guard(self.toggle_live))
        self.bind("<r>", guard(self.toggle_record))
        self.bind("<m>", guard(self.add_marker))
        self.bind("<o>", guard(self.pick_file))

    # -------------------------------------------------------------- source
    def toggle_live(self) -> None:
        self.go_offline() if self.state.mode == LIVE else self.go_live()

    def go_live(self) -> None:
        """Connect to the board. Discards a loaded file, keeps live rows."""
        if self.state.mode == FILE:
            self.state.reset()
            self.state.source_name = ""
        self.state.mode = LIVE
        self.state.follow()
        self._use(self.serial)
        self.nb.select(self.live)

    def go_offline(self) -> None:
        """Stop reading the board and release the port, keeping the rows.

        This is what lets `pjw capture` run while the monitor is open; a live
        connection holds the VCP exclusively.

        The mode is set BEFORE the source is dropped: `_use` repaints the
        header, and reading the old mode there left the badge saying LIVE with
        nothing connected - the exact ambiguity that badge exists to prevent."""
        self.state.mode = OFFLINE
        self.state.following = False
        self._use(None)
        self.lbl_rec.config(text=f"offline - port released, "
                                 f"{self.state.total} rows kept", fg=th.DIM)

    def _use(self, src: sources.SerialSource | None) -> None:
        if self.source:
            self.source.stop()
        # Anything still queued belongs to the source being dropped. Left
        # there, those rows are appended to whatever comes next - loading a
        # capture after a live session really did add two board frames to the
        # end of the file's 265, which is the exact source-mixing these modes
        # exist to prevent.
        self._drain_queue()
        self.source = src
        if src:
            src.start(self.q)
        self._show_source()

    def _drain_queue(self) -> None:
        while True:
            try:
                self.q.get_nowait()
            except queue.Empty:
                return

    def pick_file(self) -> None:
        path = filedialog.askopenfilename(
            parent=self, title="Load a capture",
            initialdir=str(self.data_dir if self.data_dir.exists() else REPO),
            filetypes=[("Telemetry captures", "*.csv"), ("All files", "*.*")])
        if path:
            self.load_file(Path(path))

    def load_file(self, path: Path | None) -> None:
        """Load a capture from anywhere. Never raises at the user."""
        if path is None:                                 # library "clear"
            self.go_live()
            return
        self._use(None)                                  # free the port first
        try:
            n = self.state.load_file(Path(path))
        except (OSError, ValueError) as e:
            self.lbl_rec.config(text=f"cannot load {Path(path).name}: {e}",
                                fg=th.BAD)
            return
        self.timeline.attach(self.state)
        self.timeline.playing = False
        self.lbl_rec.config(text=f"loaded {n} rows from {Path(path).name}",
                            fg=th.OK)
        self._show_source()
        self.nb.select(self.live)

    def _show_source(self) -> None:
        st = self.state
        self.header.show_source(st.mode, st.source_name or self.serial.label,
                                self.status_text)
        self.btn_live.config(
            text="◼ Go Offline" if st.mode == LIVE else "● Go Live",
            fg=th.WARN if st.mode == LIVE else th.LIVE)
        self.btn_mark.config(fg=th.FG if self.rec.active else th.FAINT)

    def _send_to_slot(self, slot: str, path: Path) -> None:
        self.compare.load(slot, path)
        self.nb.select(self.compare)

    def send_segment(self, slot: str) -> None:
        """Send the marked stretch under the cursor to a comparison slot."""
        segment = self.state.segment_at(self.state.cursor)
        if segment is None:
            self.lbl_rec.config(
                text="no segment here - segments come from markers (M)",
                fg=th.WARN)
            return
        start, end, label = segment
        self.compare.set(slot, f"{self.state.source_name or 'live'}: {label}",
                         self.state.rows[start:end], "segment")
        self.nb.select(self.compare)

    def _on_scrub(self) -> None:
        """The cursor moved: repaint now rather than waiting for the tick."""
        self._refresh_panels()

    # ---------------------------------------------------------------- data
    def _pump(self) -> None:
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "status":
                    self.status_text = payload
                    self._show_source()
                else:
                    self._on_line(payload)
        except queue.Empty:
            pass
        self.after(80, self._pump)

    def _on_line(self, line: str) -> None:
        row = self.state.add_line(line)
        if row is None:
            return
        if self.rec.active:
            self.rec.write(line, row)

    def _tick(self) -> None:
        """Refresh on a timer, not per row - see REFRESH_MS."""
        now = time.monotonic()
        dt, self._last_tick = now - self._last_tick, now
        self.timeline.advance(dt)
        self._refresh_panels()
        if self.rec.active:
            self._recording_status()
        self.after(REFRESH_MS, self._tick)

    def _refresh_panels(self) -> None:
        """Only the visible panel; the others catch up when selected."""
        self.header.refresh(self.state, live=self.state.mode == LIVE)
        panel = self.nb.nametowidget(self.nb.select()) if self.nb.select() else None
        if panel is not None and hasattr(panel, "refresh"):
            panel.refresh(self.state)
        self.timeline.refresh()

    # ------------------------------------------------------------- actions
    def toggle_record(self) -> None:
        if self.rec.active:
            self._stop_record()
            return

        # Two ways to record nothing, both of which used to succeed silently
        # and then fail at the analysis step with a message explaining none of
        # it. An empty capture is never what anyone wanted.
        if self.state.mode != LIVE:
            self.lbl_rec.config(text="not live - press Go Live to record",
                                fg=th.WARN)
            return
        if not self.state.rows or self.state.stale:
            self.lbl_rec.config(
                text="no telemetry arriving - board running, `csv telemetry` ON?",
                fg=th.WARN)
            return

        label = simpledialog.askstring(
            "Start experiment",
            "Describe this run - it goes in the report:\n"
            "(e.g. 'smiling, bright light' or 'neutral, evening')",
            parent=self)
        if label is None:
            return

        self.rec.data_dir = self.data_dir
        self.rec.start(label.strip() or "unlabelled", self.state.cols,
                       provenance.snapshot(self.paths, repo=REPO))
        self.btn_rec.config(text="■ Stop", fg=th.WARN)
        self.btn_mark.config(fg=th.FG)

    def add_marker(self) -> None:
        """Stamp an event into the capture, to segment it offline later."""
        if not self.rec.active:
            self.lbl_rec.config(text="markers need a recording in progress",
                                fg=th.WARN)
            return
        note = simpledialog.askstring(
            "Marker", "What happened?\n(e.g. 'turned away', 'lights on')",
            parent=self)
        if not note:
            return
        self.rec.mark(note.strip(), self.state.current.get("frame", self.rec.rows))
        self.lbl_rec.config(text=f"marked: {note.strip()}", fg=th.OK)

    def _recording_status(self) -> None:
        limit = _int_or(self.dur_var.get(), 0)
        if limit and self.rec.seconds >= limit:
            self._stop_record()
            return
        # Coverage is the number worth watching while it is still fixable.
        good = self.rec.coverage >= recorder.MIN_COVERAGE
        self.lbl_rec.config(
            text=f"● {self.rec.label}  {self.rec.rows} rows  "
                 f"{self.rec.seconds:.0f}s" + (f"/{limit}s" if limit else "")
                 + f"  face {self.rec.coverage:.0f}%",
            fg=th.BAD if good else th.WARN)

    def _stop_record(self) -> None:
        result = self.rec.stop()
        self.btn_rec.config(text="● Record", fg=th.BAD)
        self.btn_mark.config(fg=th.FAINT)
        if not result.kept:
            self.lbl_rec.config(text=result.message, fg=th.BAD)
            return

        # Markdown only. Figures are an explicit choice in the Library: they
        # cost a matplotlib import and several seconds, on every single stop.
        try:
            report.write_markdown(result.path, self.rec.label)
            self.lbl_rec.config(
                text=result.message,
                fg=th.OK if result.coverage >= recorder.MIN_COVERAGE else th.WARN)
        except Exception as e:                           # noqa: BLE001
            self.lbl_rec.config(text=f"raw saved, summary failed: {e}",
                                fg=th.WARN)
        self.library.rescan()

    def reset(self) -> None:
        self.state.reset()
        self.timeline.attach(self.state)
        self.lbl_rec.config(text="stats reset", fg=th.DIM)

    def screenshot(self) -> None:
        """The window as a PNG, for slides.

        A grab of the screen region rather than a canvas dump, because the
        window is a dozen widgets and Tk can only export one canvas at a
        time."""
        try:
            from PIL import ImageGrab
        except ImportError:
            self.lbl_rec.config(text="screenshots need Pillow (pip install pillow)",
                                fg=th.WARN)
            return
        self.update_idletasks()
        box = (self.winfo_rootx(), self.winfo_rooty(),
               self.winfo_rootx() + self.winfo_width(),
               self.winfo_rooty() + self.winfo_height())
        out = self.data_dir / f"monitor_{datetime.now():%Y%m%d_%H%M%S}.png"
        out.parent.mkdir(parents=True, exist_ok=True)
        ImageGrab.grab(box).save(out)
        self.lbl_rec.config(text=f"saved {out.name}", fg=th.OK)

    # ----------------------------------------------------------- persistence
    #: Window geometry and the last tab, remembered between runs. This is host
    #: tool state, not the firmware SETTINGS, which stay deliberately
    #: non-persistent so every boot of the board starts from a known place.
    def _prefs_path(self) -> Path:
        return PREFS

    def _load_prefs(self) -> None:
        import json

        try:
            prefs = json.loads(self._prefs_path().read_text())
        except Exception:                                # noqa: BLE001
            return
        if geom := prefs.get("geometry"):
            self.geometry(geom)
        if (tab := prefs.get("tab")) is not None:
            try:
                self.nb.select(tab)
            except tk.TclError:
                pass

    def _save_prefs(self) -> None:
        import json

        try:
            self._prefs_path().write_text(json.dumps(
                {"geometry": self.winfo_geometry(),
                 "tab": self.nb.index(self.nb.select())}, indent=1))
        except Exception:                                # noqa: BLE001
            pass                                         # never block closing

    def _on_close(self) -> None:
        self._save_prefs()
        if self.source:
            self.source.stop()
        if self.rec.active:
            self.rec.stop()
        self.destroy()


def _int_or(text: str, fallback: int) -> int:
    try:
        return int(text)
    except (TypeError, ValueError):
        return fallback


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="pjw monitor",
                                 description="Live FER telemetry dashboard")
    ap.add_argument("--port", help="serial port (default: find the ST-LINK VCP)")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--replay", type=Path, help="open a capture instead of the board")
    a = ap.parse_args(argv)
    Monitor(a.port, a.baud, replay=a.replay).mainloop()
