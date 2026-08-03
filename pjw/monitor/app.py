"""The window: a pinned header, tabs, and a pinned footer.

THE FOOTER IS PACKED BEFORE THE NOTEBOOK. That one line is the fix for the bug
that started this rewrite. The old layout packed the expanding content first,
so when the window was smaller than the content - which it was, by 130 px, at
the default geometry - pack gave the table everything and the button bar one
pixel. "Start experiment" was not missing; it was crushed to invisibility.

Packing the fixed chrome first means the notebook absorbs any shortfall, which
it can, because a chart simply gets shorter. There is a test that measures it.
"""
from __future__ import annotations

import argparse
import queue
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import simpledialog, ttk

from .. import config, provenance, report
from . import sources, theme as th
from .header import HeaderBar
from .panels.compare import ComparePanel
from .panels.emotion import EmotionPanel
from .panels.library import LibraryPanel
from .panels.live import LivePanel
from .panels.timing import TimingPanel
from .state import State

REPO = Path(__file__).resolve().parents[3]
DATA_DIR = REPO / "docs" / "data"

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
        self.geometry("1060x760")

        self.q: queue.Queue = queue.Queue()
        self.state = State()
        # Resolved once: provenance needs the signed image, and discovery
        # walks the filesystem. Failing here must not stop the window opening.
        try:
            self.paths = config.load(REPO)
        except Exception:                                # noqa: BLE001
            self.paths = None
        self.source: sources.Source | None = None
        self.serial = sources.SerialSource(port, baud)
        self.status_text = "starting..."

        self.recording = False
        self.rec_file = None
        self.rec_path: Path | None = None
        self.rec_rows = 0
        self.exp_label = ""
        self.exp_t0 = 0.0

        th.apply_ttk(self)
        self._build()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        if autostart:
            if replay:
                self.start_replay(replay)
            else:
                self._use(self.serial)
            self.after(80, self._pump)
            self.after(REFRESH_MS, self._tick)

    # ------------------------------------------------------------------ UI
    def _build(self) -> None:
        colours = report.EMO_COLOURS

        self.header = HeaderBar(self)
        self.header.pack(side="top", fill="x", padx=th.S4, pady=(th.S3, th.S2))

        # --- the fix: fixed chrome claims its space before the tabs do ----
        self._build_footer()

        nb = ttk.Notebook(self, style="T.TNotebook")
        nb.pack(side="top", fill="both", expand=True, padx=th.S3, pady=(th.S2, 0))
        self.nb = nb

        self.live = LivePanel(nb, colours)
        self.emotion = EmotionPanel(nb, colours)
        self.timing = TimingPanel(nb)
        self.library = LibraryPanel(nb, DATA_DIR, self.start_replay,
                                    self._send_to_slot)
        self.compare = ComparePanel(nb, colours, DATA_DIR)
        for panel, name in ((self.live, "Live"), (self.emotion, "Emotion"),
                            (self.timing, "Timing"), (self.library, "Library"),
                            (self.compare, "Compare")):
            nb.add(panel, text=name)

        # Minimum size that still shows the chrome plus a usable tab, so the
        # crushed-footer failure cannot be recreated by dragging.
        self.update_idletasks()
        self.minsize(940, self.header.winfo_reqheight()
                     + self.footer.winfo_reqheight() + 300)

    def _build_footer(self) -> None:
        self.footer = tk.Frame(self, bg=th.BG)
        self.footer.pack(side="bottom", fill="x", padx=th.S4,
                         pady=(th.S2, th.S3))

        # Getting back to the board must be one obvious click. It used to be a
        # "Stop" button inside the Library tab's transport, which is not a
        # place anyone would look for "show me the board again".
        self.btn_live = th.button(self.footer, "● Live", self.go_live, th.LIVE)
        self.btn_live.pack(side="left")
        self.btn_rec = th.button(self.footer, "● Start experiment",
                                 self.toggle_record, th.BAD)
        self.btn_rec.pack(side="left", padx=(th.S2, 0))
        th.button(self.footer, "Reset stats", self.reset
                  ).pack(side="left", padx=(th.S2, 0))
        th.button(self.footer, "Open data folder", self._open_folder
                  ).pack(side="left", padx=(th.S2, 0))
        self.lbl_rec = tk.Label(self.footer, text="", bg=th.BG, fg=th.DIM,
                                font=th.F_MONO)
        self.lbl_rec.pack(side="right")

    # -------------------------------------------------------------- source
    def _use(self, src: sources.Source | None) -> None:
        if self.source:
            self.source.stop()
        self.source = src
        if src:
            src.start(self.q)
        self.library.attach(src if isinstance(src, sources.ReplaySource) else None)
        self._show_source()

    def start_replay(self, path: Path | None) -> None:
        """Switch to a recorded capture, or back to the board when None.

        Stopping the serial source releases the port, which is why `pjw
        capture` cannot run while the monitor is live-connected."""
        if path is None:
            self.state.reset()
            self._use(self.serial)
            return
        try:
            src = sources.ReplaySource(path)
        except OSError as e:
            self.lbl_rec.config(text=f"cannot open {path.name}: {e}", fg=th.BAD)
            return
        self.state.reset()
        self._use(src)
        self.nb.select(self.live)

    def go_live(self) -> None:
        """Back to the board, from anywhere."""
        if self.replaying:
            self.start_replay(None)
            self.lbl_rec.config(text="live", fg=th.LIVE)
        self.nb.select(self.live)

    @property
    def replaying(self) -> bool:
        return self.source is not None and self.source.kind == "replay"

    def _show_source(self) -> None:
        self.header.show_source(self.source, self.status_text)
        # The active source is stated twice - header badge and footer button -
        # because mistaking a recording for the board is the one error this
        # window must never invite.
        self.btn_live.config(fg=th.DIM if not self.replaying else th.LIVE,
                             text="● Live" if not self.replaying
                             else "● Back to Live")

    def _send_to_slot(self, slot: str, path: Path) -> None:
        self.compare.load(slot, path)
        self.nb.select(self.compare)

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
        if self.recording and self.rec_file:
            self.rec_file.write(line + "\n")
            self.rec_rows += 1

    def _tick(self) -> None:
        """Refresh on a timer, not per row - see REFRESH_MS.

        Only the visible panel is redrawn; the others catch up when selected."""
        self.header.refresh(self.state,
                            live=self.source is not None
                            and self.source.kind == "live")
        panel = self.nb.nametowidget(self.nb.select()) if self.nb.select() else None
        if panel is not None and hasattr(panel, "refresh"):
            panel.refresh(self.state)
        self.library.tick()
        if self.recording:
            self.lbl_rec.config(
                text=f"● recording {self.exp_label}  {self.rec_rows} rows  "
                     f"{datetime.now().timestamp() - self.exp_t0:.0f}s",
                fg=th.BAD)
        self.after(REFRESH_MS, self._tick)

    # ------------------------------------------------------------- actions
    def toggle_record(self) -> None:
        """Start / stop a labelled experiment.

        Stopping writes the raw CSV untouched, plus a markdown summary and a
        figure. The raw file is never rewritten by the analysis: a number in a
        report has to be reproducible from the file sitting next to it."""
        if self.recording:
            self._stop_record()
            return

        # Two ways to record nothing, both of which used to succeed silently
        # and then fail at the analysis step with a message that explained
        # none of it. An empty capture is never what anyone wanted.
        if self.replaying:
            self.lbl_rec.config(
                text="that would just copy the file - press Live first",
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
        label = label.strip() or "unlabelled"

        DATA_DIR.mkdir(parents=True, exist_ok=True)
        slug = "".join(c if c.isalnum() else "_" for c in label.lower())[:32]
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        meta = provenance.snapshot(self.paths, repo=REPO)
        build = provenance.tag(meta)
        self.rec_path = DATA_DIR / (
            f"exp_{slug}_{stamp}" + (f"_{build}" if build else "") + ".csv")
        self.rec_file = self.rec_path.open("w", newline="", encoding="utf-8")
        # Provenance first, then the header. A capture has to say which build
        # produced it; six months on, a number nobody can trace to a firmware
        # image is an anecdote.
        self.rec_file.write(provenance.header({**meta, "label": label}))
        # Self-describing offline: a connection made mid-stream never sees the
        # board's own header line.
        self.rec_file.write(",".join(self.state.cols) + "\n")
        self.rec_rows = 0
        self.exp_label = label
        self.exp_t0 = datetime.now().timestamp()
        self.recording = True
        self.btn_rec.config(text="■ Stop experiment", fg=th.WARN)
        self.lbl_rec.config(text=f"recording: {label}", fg=th.BAD)

    def _stop_record(self) -> None:
        self.recording = False
        if self.rec_file:
            self.rec_file.close()
            self.rec_file = None
        self.btn_rec.config(text="● Start experiment", fg=th.BAD)
        secs = datetime.now().timestamp() - self.exp_t0

        if not self.rec_rows:
            # A header and nothing else. Leaving it on disk means it shows up
            # in the library as a capture, which it is not.
            self.rec_path.unlink(missing_ok=True)
            self.lbl_rec.config(
                text=f"nothing recorded in {secs:.0f}s - no telemetry arriving",
                fg=th.BAD)
            return

        self.lbl_rec.config(text=f"analysing {self.rec_rows} rows...", fg=th.DIM)
        self.update_idletasks()
        try:
            report.analyse(self.rec_path, self.exp_label)
            self.lbl_rec.config(
                text=f"{self.rec_rows} rows, {secs:.0f}s -> "
                     f"{self.rec_path.stem}.csv/.md/.png", fg=th.OK)
        except Exception as e:                           # noqa: BLE001
            self.lbl_rec.config(text=f"raw saved, analysis failed: {e}",
                                fg=th.WARN)
        self.library.rescan()

    def reset(self) -> None:
        self.state.reset()
        self.lbl_rec.config(text="stats reset", fg=th.DIM)

    def _open_folder(self) -> None:
        import subprocess

        DATA_DIR.mkdir(parents=True, exist_ok=True)
        subprocess.Popen(["explorer", str(DATA_DIR)])    # noqa: S607

    def _on_close(self) -> None:
        if self.source:
            self.source.stop()
        if self.rec_file:
            self.rec_file.close()
        self.destroy()


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="pjw monitor",
                                 description="Live FER telemetry dashboard")
    ap.add_argument("--port", help="serial port (default: find the ST-LINK VCP)")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--replay", type=Path, help="open a capture instead of the board")
    a = ap.parse_args(argv)
    Monitor(a.port, a.baud, replay=a.replay).mainloop()
