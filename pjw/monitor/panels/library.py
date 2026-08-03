"""Library: every capture on disk, with enough about each to choose one.

Choosing a run should not mean remembering a filename. The columns are the
numbers you would otherwise have to open the file to learn - notably face
coverage, which is what tells you whether a capture is worth anything. The 60 s
baseline has 19% coverage, and its emotion figures are one ten-second pose
rather than a distribution.

Transport lives in the timeline strip, not here, because scrubbing is only
useful while looking at the data.
"""
from __future__ import annotations

import re
import statistics
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import messagebox, ttk

from ... import provenance, report
from ... import telemetry as T
from .. import theme as th

COLS = ("label", "when", "build", "rows", "duration", "face", "loop")
WIDTHS = {"label": 210, "when": 108, "build": 92, "rows": 58, "duration": 68,
          "face": 58, "loop": 70}
_STAMP = re.compile(r"_(\d{8})_(\d{6})")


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
    label = meta.get("label") or (
        stem.removeprefix("exp_").replace("_", " ").strip() or path.stem)
    return {"path": path, "label": label, "when": when, "rows": len(rows),
            "duration": len(rows) * loop / 1000.0,
            "face": 100.0 * faces / max(len(rows), 1), "loop": loop,
            "build": meta.get("image") or meta.get("commit", "") or "-"}


class LibraryPanel(tk.Frame):
    def __init__(self, parent: tk.Misc, data_dir: Path, on_load, on_send):
        super().__init__(parent, bg=th.BG)
        self.data_dir = data_dir
        self.on_load = on_load
        self.on_send = on_send
        self.items: dict[str, dict] = {}

        head = tk.Frame(self, bg=th.BG)
        head.pack(fill="x", padx=th.S3, pady=(th.S2, 2))
        th.caption(head, f"captures in {data_dir.name}/ - double-click to load"
                   ).pack(side="left")
        th.button(head, "Rescan", self.rescan).pack(side="right")

        self.tree = ttk.Treeview(self, columns=COLS, show="headings",
                                 style="T.Treeview", selectmode="extended")
        for c in COLS:
            self.tree.heading(c, text=c)
            self.tree.column(c, width=WIDTHS[c],
                             anchor="w" if c == "label" else "center")
        self.tree.pack(fill="both", expand=True, padx=th.S3, pady=(th.S1, th.S2))
        self.tree.bind("<Double-1>", lambda _e: self._load())
        self.tree.bind("<Delete>", lambda _e: self._delete())

        acts = tk.Frame(self, bg=th.BG)
        acts.pack(fill="x", padx=th.S3, pady=(0, th.S3))
        th.button(acts, "⏏ Load", self._load, th.REPLAY).pack(side="left")
        th.button(acts, "Send to A",
                  lambda: self._send("A")).pack(side="left", padx=(th.S2, 0))
        th.button(acts, "Send to B",
                  lambda: self._send("B")).pack(side="left", padx=(th.S1, 0))
        th.button(acts, "Summary",
                  lambda: self._analyse(False)).pack(side="left", padx=(th.S3, 0))
        th.button(acts, "Figures",
                  lambda: self._analyse(True)).pack(side="left", padx=(th.S1, 0))
        th.button(acts, "Figures (paper)",
                  lambda: self._analyse(True, "paper")
                  ).pack(side="left", padx=(th.S1, 0))
        th.button(acts, "Delete", self._delete).pack(side="right")
        self.status = th.caption(acts, "", font=th.F_MONO)
        self.status.pack(side="right", padx=th.S3)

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

    def selected(self) -> list[Path]:
        return [self.items[i]["path"] for i in self.tree.selection()
                if i in self.items]

    def _load(self) -> None:
        paths = self.selected()
        if paths:
            self.on_load(paths[0])

    def _send(self, slot: str) -> None:
        paths = self.selected()
        if paths:
            self.on_send(slot, paths[0])

    def _analyse(self, figures: bool, style: str = "screen") -> None:
        """Summaries always; figures only when asked.

        Drawing them cost a matplotlib import and several seconds on every
        recording stop, whether or not anyone wanted a picture."""
        paths = self.selected()
        if not paths:
            self.status.config(text="select a capture first", fg=th.WARN)
            return
        self.status.config(text=f"working on {len(paths)}...", fg=th.DIM)
        self.update_idletasks()
        done, failed = 0, []
        for p in paths:
            label = provenance.read(p).get("label", p.stem)
            try:
                if figures:
                    report.analyse(p, label, style=style)
                else:
                    report.write_markdown(p, label)
                done += 1
            except Exception as e:                       # noqa: BLE001
                failed.append(f"{p.name}: {e}")
        self.status.config(
            text=f"{done} written" + (f", {len(failed)} failed" if failed else ""),
            fg=th.WARN if failed else th.OK)

    def _delete(self) -> None:
        paths = self.selected()
        if not paths:
            return
        names = "\n".join(p.name for p in paths[:8])
        more = f"\n... and {len(paths) - 8} more" if len(paths) > 8 else ""
        if not messagebox.askyesno(
                "Delete captures",
                f"Delete {len(paths)} capture(s) and their reports?\n\n"
                f"{names}{more}\n\nThis cannot be undone.", parent=self):
            return
        for p in paths:
            for suffix in (".csv", ".md", ".png", ".svg"):
                p.with_suffix(suffix).unlink(missing_ok=True)
        self.rescan()
        self.status.config(text=f"deleted {len(paths)}", fg=th.DIM)
