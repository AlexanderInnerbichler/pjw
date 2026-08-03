"""Spins: does the machine pay out at the rate it claims, and does the face
it saw make any difference?

The game raises the odds when the player is not smiling and lowers them when
they are. That is the mechanic the whole project is built around, and until now
nothing checked whether it actually behaves that way - the win chance was
displayed, but never compared against what happened.

Two questions, one pass over the data:

    calibration   spins grouped by the odds they were played at, observed
                  against expected. A machine claiming 35% should win about a
                  third of those.
    by emotion    win rate for each face the model reported at the moment the
                  button was pressed.

Both come with an interval, because this project will never have many spins and
"2 of 19" is not evidence of a 10.5% win rate.
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from ... import telemetry as T
from .. import theme as th
from .. import widgets as W
from ..state import State

BUCKETS = ((0, 20), (20, 30), (30, 40), (40, 50), (50, 60), (60, 101))
COLS = ("emotion", "spins", "wins", "observed", "mean chance", "95% interval")
WIDTHS = {"emotion": 92, "spins": 62, "wins": 58, "observed": 84,
          "mean chance": 96, "95% interval": 120}


class SpinsPanel(tk.Frame):
    def __init__(self, parent: tk.Misc, colours: tuple[str, ...]):
        super().__init__(parent, bg=th.BG)
        self.colours = colours

        self.summary = th.caption(self, "", font=th.F_MONO)
        self.summary.pack(anchor="w", padx=th.S3, pady=(th.S2, th.S1))

        th.caption(self, "every spin, placed at the odds it was played at. "
                         "Top row won, bottom row lost; colour is the face the "
                         "model reported at that moment."
                   ).pack(anchor="w", padx=th.S3, pady=(th.S2, 2))
        self.strip = tk.Canvas(self, height=104, bg=th.PLOT,
                               highlightthickness=0)
        self.strip.pack(fill="x", padx=th.S3)

        th.caption(self, "calibration - observed win rate against the odds the "
                         "machine offered. Bars should sit on the line."
                   ).pack(anchor="w", padx=th.S3, pady=(th.S3, 2))
        self.calib = tk.Canvas(self, height=132, bg=th.PLOT,
                               highlightthickness=0)
        self.calib.pack(fill="x", padx=th.S3)

        th.caption(self, "by the face at the moment of the press"
                   ).pack(anchor="w", padx=th.S3, pady=(th.S3, 2))
        self.tree = ttk.Treeview(self, columns=COLS, show="headings",
                                 style="T.Treeview", height=8)
        for c in COLS:
            self.tree.heading(c, text=c)
            self.tree.column(c, width=WIDTHS[c],
                             anchor="w" if c == "emotion" else "center")
        self.tree.pack(fill="both", expand=True, padx=th.S3, pady=(0, th.S3))

    # ----------------------------------------------------------------------
    def refresh(self, st: State) -> None:
        spins = T.spins(st.window(None))
        self._summarise(spins)
        self._draw_strip(spins)
        self._draw_calibration(spins)
        self._fill(spins)

    def _summarise(self, spins: list[T.Spin]) -> None:
        if not spins:
            self.summary.config(text="no spins yet", fg=th.FAINT)
            return
        wins = sum(s.won for s in spins)
        expected = sum(s.chance for s in spins) / len(spins)
        observed = 100.0 * wins / len(spins)
        lo, hi = T.wilson(wins, len(spins))
        # Whether the claim is even testable at this sample size matters more
        # than the point estimate, so it is said first.
        agrees = lo <= expected <= hi
        self.summary.config(
            text=f"{len(spins)} spins, {wins} wins   |   observed "
                 f"{observed:.1f}%  (95% CI {lo:.0f}-{hi:.0f}%)   |   "
                 f"offered {expected:.1f}%   |   "
                 + ("consistent" if agrees else "OUTSIDE the interval"),
            fg=th.OK if agrees else th.WARN)

    def _draw_strip(self, spins: list[T.Spin]) -> None:
        if not spins:
            W.clear(self.strip, "no spins in this capture")
            return
        w, h = W.clear(self.strip)
        pad = 34
        lo = min(min(s.chance for s in spins), 20)
        hi = max(max(s.chance for s in spins), 60)
        span = (hi - lo) or 1

        for label, y in (("won", h * 0.30), ("lost", h * 0.72)):
            self.strip.create_line(pad, y, w - 8, y, fill=th.GRID)
            self.strip.create_text(4, y, anchor="w", fill=th.DIM,
                                   font=th.F_TINY, text=label)
        for pct in range(int(lo // 10 * 10), int(hi) + 1, 10):
            x = pad + (pct - lo) / span * (w - pad - 8)
            self.strip.create_line(x, 8, x, h - 14, fill=th.GRID, dash=(2, 4))
            self.strip.create_text(x, h - 6, fill=th.FAINT, font=th.F_TINY,
                                   text=f"{pct}%")

        for i, s in enumerate(spins):
            x = pad + (s.chance - lo) / span * (w - pad - 8)
            y = h * (0.30 if s.won else 0.72)
            # Nudge overlapping spins apart; several land on the same odds.
            y += ((i % 3) - 1) * 5
            colour = (self.colours[s.emotion] if 0 <= s.emotion < len(self.colours)
                      else th.FAINT)
            r = 5 if s.won else 3
            self.strip.create_oval(x - r, y - r, x + r, y + r, fill=colour,
                                   outline=th.WIN if s.won else "",
                                   width=2 if s.won else 0)

    def _draw_calibration(self, spins: list[T.Spin]) -> None:
        groups = [(lo, hi, [s for s in spins if lo <= s.chance < hi])
                  for lo, hi in BUCKETS]
        groups = [g for g in groups if g[2]]
        if not groups:
            W.clear(self.calib, "no spins to calibrate")
            return
        w, h = W.clear(self.calib)
        base, pad = h - 18, 30
        cell = (w - pad - 8) / len(groups)

        for frac in (0.25, 0.5, 0.75, 1.0):
            y = base - frac * (base - 10)
            self.calib.create_line(pad, y, w - 8, y, fill=th.GRID)
            self.calib.create_text(4, y, anchor="w", fill=th.FAINT,
                                   font=th.F_TINY, text=f"{frac * 100:.0f}%")

        for i, (lo, hi, group) in enumerate(groups):
            x = pad + i * cell
            wins = sum(s.won for s in group)
            observed = wins / len(group)
            expected = sum(s.chance for s in group) / len(group) / 100.0
            lo_ci, hi_ci = T.wilson(wins, len(group))

            bw = cell * 0.42
            self.calib.create_rectangle(
                x + cell * 0.08, base - observed * (base - 10),
                x + cell * 0.08 + bw, base, fill=th.OK, outline="")
            # The interval is the honest part: with four spins in a bucket the
            # bar means almost nothing, and this shows that at a glance.
            self.calib.create_line(x + cell * 0.08 + bw / 2,
                                   base - hi_ci / 100 * (base - 10),
                                   x + cell * 0.08 + bw / 2,
                                   base - lo_ci / 100 * (base - 10),
                                   fill=th.FG, width=1)
            y_exp = base - expected * (base - 10)
            self.calib.create_line(x + cell * 0.04, y_exp, x + cell * 0.94,
                                   y_exp, fill=th.WIN, width=2)
            self.calib.create_text(x + cell / 2, h - 6, fill=th.DIM,
                                   font=th.F_TINY,
                                   text=f"{lo}-{hi if hi < 101 else 100}%  n={len(group)}")

    def _fill(self, spins: list[T.Spin]) -> None:
        for item in self.tree.get_children():
            self.tree.delete(item)
        if not spins:
            return
        seen = sorted({s.emotion for s in spins})
        for e in seen:
            group = [s for s in spins if s.emotion == e]
            wins = sum(s.won for s in group)
            lo, hi = T.wilson(wins, len(group))
            name = T.EMOTIONS[e] if 0 <= e < len(T.EMOTIONS) else "(no face)"
            self.tree.insert("", "end", values=(
                name, len(group), wins, f"{100.0 * wins / len(group):.0f}%",
                f"{sum(s.chance for s in group) / len(group):.1f}%",
                f"{lo:.0f}-{hi:.0f}%"))
