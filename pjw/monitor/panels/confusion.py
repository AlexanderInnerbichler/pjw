"""Confusion: which classes the model cannot separate.

There is no ground truth on the board, so a real confusion matrix cannot be
built - nothing here knows what the face was actually doing. What can be built
from the score vector already recorded is the next most useful thing: for every
frame, who won and who came second.

That is a statement about the model rather than about any frame. A pair that
dominates is two classes the network is repeatedly torn between, and if the
margin between them is small it is not distinguishing them at all. This is the
evidence behind driving the game from a binary smile test instead of a
seven-way one.
"""
from __future__ import annotations

import tkinter as tk

from ... import telemetry as T
from .. import theme as th
from .. import widgets as W
from ..state import WINDOWS, State

CELL = 46
LABEL_W = 78
TOP_H = 22


class ConfusionPanel(tk.Frame):
    def __init__(self, parent: tk.Misc, colours: tuple[str, ...]):
        super().__init__(parent, bg=th.BG)
        self.colours = colours
        self.window_var = tk.StringVar(value=WINDOWS[3][0])

        head = tk.Frame(self, bg=th.BG)
        head.pack(fill="x", padx=th.S3, pady=(th.S2, 2))
        th.caption(head, "for every scored frame: which class won (row), and "
                         "which came second (column)").pack(side="left")

        self.grid_canvas = tk.Canvas(self, bg=th.PLOT, highlightthickness=0)
        self.grid_canvas.pack(fill="both", expand=True, padx=th.S3,
                              pady=(th.S1, th.S2))
        self.grid_canvas.bind("<Motion>", self._hover)
        self.grid_canvas.bind("<Leave>", lambda _e: self.hint.config(text=""))
        self._cells: dict[tuple[int, int], int] = {}
        self._cell_px = CELL

        self.hint = th.caption(self, "", font=th.F_MONO, fg=th.FG)
        self.hint.pack(anchor="w", padx=th.S3)
        self.summary = th.caption(self, "", font=th.F_MONO)
        self.summary.pack(anchor="w", padx=th.S3, pady=(0, th.S3))

    def refresh(self, st: State) -> None:
        rows = T.usable(st.window(None))
        pairs = T.runner_up_pairs(rows)
        self._cells = pairs
        self._draw(pairs)
        self._summarise(pairs, rows)

    def _hover(self, event) -> None:
        """Which pair is under the pointer, and what it means."""
        if not self._cells:
            return
        j = int((event.x - LABEL_W) // self._cell_px)
        i = int((event.y - TOP_H) // self._cell_px)
        n = len(T.EMOTIONS)
        if not (0 <= i < n and 0 <= j < n) or i == j:
            self.hint.config(text="")
            return
        count = self._cells.get((i, j), 0)
        total = sum(v for (w, _x), v in self._cells.items() if w == i) or 1
        self.hint.config(
            text=f"{T.EMOTIONS[i]} won with {T.EMOTIONS[j]} second: "
                 f"{count} frames - {100.0 * count / total:.0f}% of the times "
                 f"{T.EMOTIONS[i]} won")

    def _draw(self, pairs: dict[tuple[int, int], int]) -> None:
        if not pairs:
            W.clear(self.grid_canvas,
                    "no scored frames yet - needs a face and the score columns")
            return
        w, h = W.clear(self.grid_canvas)
        n = len(T.EMOTIONS)
        cell = min(CELL, max((w - LABEL_W) // n, 18),
                   max((h - TOP_H - 18) // n, 18))
        self._cell_px = cell                     # the hover maths needs this
        top = max(pairs.values())

        for j, name in enumerate(T.EMOTIONS):
            x = LABEL_W + j * cell + cell / 2
            self.grid_canvas.create_text(x, TOP_H / 2, fill=self.colours[j],
                                         font=th.F_TINY, text=name[:5])
        for i, name in enumerate(T.EMOTIONS):
            y = TOP_H + i * cell + cell / 2
            self.grid_canvas.create_text(LABEL_W - 6, y, anchor="e",
                                         fill=self.colours[i], font=th.F_TINY,
                                         text=name)
            for j in range(n):
                x = LABEL_W + j * cell
                count = pairs.get((i, j), 0)
                if i == j:
                    # A class cannot be its own runner-up; mark the diagonal so
                    # the grid reads as a matrix rather than as missing data.
                    self.grid_canvas.create_rectangle(
                        x + 1, y - cell / 2 + 1, x + cell - 1, y + cell / 2 - 1,
                        fill=th.BG, outline="")
                    continue
                shade = count / top if top else 0.0
                self.grid_canvas.create_rectangle(
                    x + 1, y - cell / 2 + 1, x + cell - 1, y + cell / 2 - 1,
                    fill=_heat(shade), outline="")
                if count:
                    self.grid_canvas.create_text(
                        x + cell / 2, y, font=th.F_TINY,
                        fill=th.BG if shade > 0.55 else th.DIM, text=str(count))

    def _summarise(self, pairs: dict[tuple[int, int], int], rows: list) -> None:
        if not pairs:
            self.summary.config(text="")
            return
        total = sum(pairs.values())
        ranked = sorted(pairs.items(), key=lambda kv: kv[1], reverse=True)[:3]
        parts = [f"{T.EMOTIONS[i]}→{T.EMOTIONS[j]} {100.0 * c / total:.0f}%"
                 for (i, j), c in ranked]
        self.summary.config(
            text=f"{total} scored frames   |   most contested:  "
                 + "   ".join(parts))


def _heat(t: float) -> str:
    """Dark surface to teal. One hue, so intensity reads as magnitude."""
    t = max(0.0, min(1.0, t))
    base, peak = (0x20, 0x20, 0x2a), (0x4e, 0xc9, 0xb0)
    return "#%02x%02x%02x" % tuple(
        int(b + (p - b) * t) for b, p in zip(base, peak))
