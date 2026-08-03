"""Emotion: the per-class table that used to be clipped to two rows.

Everything here comes from `telemetry.summarise` over one explicit window,
named in the header. The old version mixed windows - share over the last 240
frames, dwell over the whole session - so the two columns could not be read
against each other.

Dwell is the column that earns its place. A class with a large share and a
dwell of one or two frames is not a stable reading of anything; it is the
argmax alternating between classes the model cannot separate.
"""
from __future__ import annotations

import statistics
import tkinter as tk
from tkinter import ttk

from ... import telemetry as T
from .. import theme as th
from .. import widgets as W
from ..state import WINDOWS, State

COLS = ("emotion", "share", "frames", "conf", "dwell", "bar")
WIDTHS = {"emotion": 88, "share": 64, "frames": 62, "conf": 92,
          "dwell": 72, "bar": 240}


class EmotionPanel(tk.Frame):
    def __init__(self, parent: tk.Misc, colours: tuple[str, ...]):
        super().__init__(parent, bg=th.BG)
        self.colours = colours
        self.window_var = tk.StringVar(value=WINDOWS[1][0])

        head = tk.Frame(self, bg=th.BG)
        head.pack(fill="x", padx=th.S3, pady=(th.S2, 2))
        th.caption(head, "share of frames, mean confidence, and mean dwell "
                         "(frames a label survives before it switches)"
                   ).pack(side="left")
        th.caption(head, "window:").pack(side="left", padx=(th.S3, th.S1))
        box = ttk.Combobox(head, textvariable=self.window_var, width=14,
                           state="readonly",
                           values=[name for name, _ in WINDOWS])
        box.pack(side="left")

        self.tree = ttk.Treeview(self, columns=COLS, show="headings",
                                 style="T.Treeview", height=9)
        for c in COLS:
            self.tree.heading(c, text=c)
            self.tree.column(c, width=WIDTHS[c],
                             anchor="w" if c == "bar" else "center")
        self.tree.pack(fill="x", padx=th.S3, pady=(th.S1, th.S3))
        self._rows: dict[str, str] = {}          # key -> tree item id

        th.caption(self, "decisiveness - winner minus runner-up, per frame. "
                         "Anything left of the red line was very nearly a tie."
                   ).pack(anchor="w", padx=th.S3, pady=(0, 2))
        self.hist = tk.Canvas(self, bg=th.PLOT, highlightthickness=0)
        self.hist.pack(fill="both", expand=True, padx=th.S3, pady=(0, th.S3))

    @property
    def seconds(self) -> int | None:
        return dict(WINDOWS).get(self.window_var.get())

    def refresh(self, st: State) -> None:
        rows = st.window(self.seconds)
        s = st.summary(self.seconds)
        self._fill(s, rows)
        self._draw_hist(s)

    def _fill(self, s: T.Stats, rows: list[T.Row]) -> None:
        seen = T.usable(rows)
        wanted: list[tuple[str, tuple]] = []
        for i, name in enumerate(T.EMOTIONS):
            if i not in s.share:
                continue
            n = sum(1 for r in seen if r["emotion"] == i)
            wanted.append((name, (
                name, f"{s.share[i]:.1f}%", n, f"{s.conf[i]:.0f}%",
                f"{s.dwell.get(i, 0):.1f}", "█" * int(s.share[i] / 4))))
        if rows:
            gap = len(rows) - len(seen)
            wanted.append(("(no face)", (
                "(no face)", f"{100.0 * gap / len(rows):.1f}%", gap, "", "", "")))

        # Updated in place. The old version deleted and reinserted every row on
        # every frame at ~15 Hz, which flickers and throws away the selection.
        for key, values in wanted:
            item = self._rows.get(key)
            if item and self.tree.exists(item):
                self.tree.item(item, values=values)
            else:
                self._rows[key] = self.tree.insert("", "end", values=values)
        for key, item in list(self._rows.items()):
            if key not in {k for k, _ in wanted}:
                if self.tree.exists(item):
                    self.tree.delete(item)
                del self._rows[key]

    def _draw_hist(self, s: T.Stats) -> None:
        if not s.margins:
            W.clear(self.hist, "no scored frames in this window")
            return
        w, h = W.clear(self.hist)
        bins = [0] * 20
        for m in s.margins:
            bins[min(int(m / 5), 19)] += 1
        top = max(bins) or 1
        bw = w / len(bins)
        for i, n in enumerate(bins):
            if not n:
                continue
            bh = (n / top) * (h - 18)
            x = i * bw
            self.hist.create_rectangle(x + 1, h - 16 - bh, x + bw - 1, h - 16,
                                       fill=th.BAD if i < 2 else th.OK,
                                       outline="")
        x_tie = (10 / 100.0) * w
        self.hist.create_line(x_tie, 0, x_tie, h - 16, fill=th.BAD, dash=(3, 3))
        self.hist.create_text(x_tie + 4, 8, anchor="w", fill=th.BAD,
                              font=th.F_TINY, text="10-point tie zone")
        self.hist.create_text(4, h - 6, anchor="w", fill=th.FAINT,
                              font=th.F_TINY, text="0")
        self.hist.create_text(w - 4, h - 6, anchor="e", fill=th.FAINT,
                              font=th.F_TINY, text="100 points")
        self.hist.create_text(w / 2, h - 6, fill=th.DIM, font=th.F_TINY,
                              text=f"median {statistics.median(s.margins):.0f} "
                                   f"points, {s.tie_fraction:.0f}% near-ties")
