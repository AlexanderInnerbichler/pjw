"""Library: every capture on disk, and the transport for replaying one.

Choosing a run should not mean remembering a filename. Each row carries the
numbers you would otherwise have to open the file to learn - notably face
coverage, which is what tells you whether a capture is worth anything. The 60 s
baseline recorded at 15:50 has 19% coverage, and the emotion figures in it are
one ten-second pose rather than a distribution.
"""
from __future__ import annotations

import re
import statistics
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import ttk

from ... import provenance
from ... import telemetry as T
from .. import theme as th

COLS = ("label", "when", "build", "rows", "duration", "face", "loop")
WIDTHS = {"label": 210, "when": 108, "build": 96, "rows": 58, "duration": 68,
          "face": 58, "loop": 70}
_STAMP = re.compile(r"_(\d{8})_(\d{6})$")


def describe(path: Path) -> dict[str, object]:
    """One row of the library. Cheap enough to do on every rescan."""
    rows = T.load(path)
    calm = T.steady(rows)
    faces = sum(1 for r in rows if r.get("faces", 0) > 0)
    loop = (statistics.median([r["loop_us"] for r in calm if r.get("loop_us")])
            / 1000.0) if calm else 0.0
    stem = path.stem
    when = datetime.fromtimestamp(path.stat().st_mtime)
    m = _STAMP.search(stem)
    if m:
        stem = stem[:m.start()]
        try:
            when = datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S")
        except ValueError:
            pass
    meta = provenance.read(path)
    build = meta.get("image") or meta.get("commit", "")
    if build and stem.endswith("_" + build.split("-")[0]):
        stem = stem[:-(len(build.split("-")[0]) + 1)]    # already in the name
    label = meta.get("label") or (
        stem.removeprefix("exp_").replace("_", " ").strip() or path.stem)
    secs = len(rows) * loop / 1000.0
    return {"path": path, "label": label, "when": when, "rows": len(rows),
            "duration": secs, "face": 100.0 * faces / max(len(rows), 1),
            "loop": loop, "build": build or "-"}


class LibraryPanel(tk.Frame):
    def __init__(self, parent: tk.Misc, data_dir: Path, on_replay, on_send):
        super().__init__(parent, bg=th.BG)
        self.data_dir = data_dir
        self.on_replay = on_replay
        self.on_send = on_send
        self.items: dict[str, dict] = {}
        self.source = None                      # set by the app during replay

        head = tk.Frame(self, bg=th.BG)
        head.pack(fill="x", padx=th.S3, pady=(th.S2, 2))
        th.caption(head, f"captures in {data_dir.name}/ - double-click to replay"
                   ).pack(side="left")
        th.button(head, "Rescan", self.rescan).pack(side="right")

        self.tree = ttk.Treeview(self, columns=COLS, show="headings",
                                 style="T.Treeview", height=10)
        for c in COLS:
            self.tree.heading(c, text=c)
            self.tree.column(c, width=WIDTHS[c],
                             anchor="w" if c == "label" else "center")
        self.tree.pack(fill="both", expand=True, padx=th.S3, pady=(th.S1, th.S2))
        self.tree.bind("<Double-1>", lambda _e: self._replay())

        acts = tk.Frame(self, bg=th.BG)
        acts.pack(fill="x", padx=th.S3, pady=(0, th.S2))
        th.button(acts, "Replay", self._replay, th.REPLAY).pack(side="left")
        th.button(acts, "Send to A",
                  lambda: self._send("A")).pack(side="left", padx=(th.S2, 0))
        th.button(acts, "Send to B",
                  lambda: self._send("B")).pack(side="left", padx=(th.S1, 0))

        # --- transport -----------------------------------------------------
        self.bar = tk.Frame(self, bg=th.CARD)
        self.bar.pack(fill="x", padx=th.S3, pady=(0, th.S3))
        self.btn_play = th.button(self.bar, "▶", self._toggle_play)
        self.btn_play.pack(side="left", padx=(th.S2, th.S1), pady=th.S2)
        th.button(self.bar, "▸|", self._step).pack(side="left")
        th.button(self.bar, "Stop", self._stop).pack(side="left", padx=(th.S1, 0))

        self.speed_var = tk.StringVar(value="4x")
        for s in ("1x", "4x", "16x", "max"):
            tk.Radiobutton(self.bar, text=s, value=s, variable=self.speed_var,
                           command=self._set_speed, bg=th.CARD, fg=th.DIM,
                           selectcolor=th.CARD_HI, activebackground=th.CARD,
                           activeforeground=th.FG, font=th.F_TINY,
                           indicatoron=False, bd=0, padx=6, pady=3
                           ).pack(side="left", padx=1)

        self.pos_var = tk.DoubleVar(value=0)
        self.scrub = ttk.Scale(self.bar, from_=0, to=1, variable=self.pos_var,
                               command=self._seek, style="T.Horizontal.TScale")
        self.scrub.pack(side="left", fill="x", expand=True, padx=th.S2)
        self.lbl_pos = tk.Label(self.bar, text="--", bg=th.CARD, fg=th.DIM,
                                font=th.F_MONO)
        self.lbl_pos.pack(side="right", padx=th.S2)
        self._seeking = False
        self.rescan()

    # ----------------------------------------------------------------------
    def rescan(self) -> None:
        for item in self.tree.get_children():
            self.tree.delete(item)
        self.items.clear()
        if not self.data_dir.exists():
            return
        found = []
        for p in self.data_dir.glob("*.csv"):
            try:
                found.append(describe(p))
            except Exception:                            # noqa: BLE001
                continue                                 # unreadable, skip it
        for d in sorted(found, key=lambda d: d["when"], reverse=True):
            item = self.tree.insert("", "end", values=(
                d["label"], f"{d['when']:%m-%d %H:%M}", d["build"], d["rows"],
                f"{d['duration']:.0f}s", f"{d['face']:.0f}%",
                f"{d['loop']:.1f}ms"))
            self.items[item] = d

    def selected(self) -> Path | None:
        sel = self.tree.selection()
        return self.items[sel[0]]["path"] if sel else None

    def _replay(self) -> None:
        path = self.selected()
        if path:
            self.on_replay(path)

    def _send(self, slot: str) -> None:
        path = self.selected()
        if path:
            self.on_send(slot, path)

    # --- transport, driven by the app's ReplaySource ----------------------
    def attach(self, source) -> None:
        self.source = source
        if source:
            self.scrub.config(to=max(source.total, 1))
            self._set_speed()

    def _toggle_play(self) -> None:
        if not self.source:
            self._replay()
            return
        self.source.pause() if self.source.playing else self.source.play()

    def _step(self) -> None:
        if self.source:
            self.source.step()

    def _stop(self) -> None:
        self.on_replay(None)

    def _set_speed(self) -> None:
        if self.source:
            self.source.speed = {"1x": 1, "4x": 4, "16x": 16,
                                 "max": 0}[self.speed_var.get()]

    def _seek(self, _value: str) -> None:
        if self.source and not self._seeking:
            self.source.seek(int(float(self.pos_var.get())))

    def tick(self) -> None:
        """Called by the app: reflect playback position without fighting drags."""
        src = self.source
        if not src:
            self.lbl_pos.config(text="--")
            self.btn_play.config(text="▶")
            return
        self._seeking = True
        self.pos_var.set(src.pos)
        self._seeking = False
        self.btn_play.config(text="❚❚" if src.playing else "▶")
        self.lbl_pos.config(text=f"{src.pos}/{src.total}")
