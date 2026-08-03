"""Small reusable pieces: KPI cards, sparklines, canvas helpers.

The canvas helpers exist because every panel draws its own axes, and four
slightly different implementations of "draw a gridline with a label" is how a
dashboard ends up looking homemade.
"""
from __future__ import annotations

import tkinter as tk
from collections.abc import Sequence

from . import theme as th


class Card(tk.Frame):
    """One headline number, with an optional sparkline of where it has been.

    `set` takes the value already formatted, plus a state colour. Cards go
    grey together when the stream stalls - that shared dimming is the fastest
    way to see that nothing is arriving, so it is worth keeping."""

    def __init__(self, parent: tk.Misc, label: str, spark: bool = True):
        super().__init__(parent, bg=th.CARD)
        self.columnconfigure(0, weight=1)
        tk.Label(self, text=label, bg=th.CARD, fg=th.DIM, font=th.F_LABEL,
                 anchor="w").grid(row=0, column=0, sticky="ew",
                                  padx=th.S2, pady=(6, 0))
        self.value = tk.Label(self, text="--", bg=th.CARD, fg=th.OK,
                              font=th.F_VALUE, anchor="w")
        self.value.grid(row=1, column=0, sticky="ew", padx=th.S2)
        self.spark = Sparkline(self) if spark else None
        if self.spark:
            self.spark.grid(row=2, column=0, sticky="ew",
                            padx=th.S2, pady=(0, 6))
        else:
            self.grid_rowconfigure(2, minsize=6)

    def set(self, text: str, colour: str = th.OK) -> None:
        self.value.config(text=text, fg=colour)

    def dim(self) -> None:
        self.value.config(fg=th.FAINT)

    def trend(self, values: Sequence[float], colour: str = th.OK) -> None:
        if self.spark:
            self.spark.draw(values, colour)


class Sparkline(tk.Canvas):
    """Twenty pixels of history. Not precise, and not meant to be - it answers
    'is this drifting?' at a glance, which the number alone cannot."""

    def __init__(self, parent: tk.Misc, height: int = 20):
        super().__init__(parent, height=height, bg=th.CARD,
                         highlightthickness=0, bd=0)

    def draw(self, values: Sequence[float], colour: str) -> None:
        self.delete("all")
        pts = list(values)[-60:]
        if len(pts) < 2:
            return
        w = max(self.winfo_width(), 60)
        h = max(self.winfo_height(), 12)
        lo, hi = min(pts), max(pts)
        span = (hi - lo) or 1.0
        step = w / (len(pts) - 1)
        flat = []
        for i, v in enumerate(pts):
            flat += [i * step, h - 2 - (v - lo) / span * (h - 4)]
        self.create_line(*flat, fill=colour, width=1)


def clear(canvas: tk.Canvas, message: str = "") -> tuple[int, int]:
    """Wipe a canvas and return its usable size, or show an empty state.

    Returns (0, 0) when a message was drawn, so callers can `if not w: return`.
    Every panel needs this and every panel used to improvise it."""
    canvas.delete("all")
    w = max(canvas.winfo_width(), 1)
    h = max(canvas.winfo_height(), 1)
    if message:
        canvas.create_text(w / 2, h / 2, fill=th.FAINT, font=th.F_MONO,
                           text=message)
        return 0, 0
    return w, h


def hgrid(canvas: tk.Canvas, w: int, h: int, top: float, unit: str = "",
          divisions: int = 4) -> None:
    """Horizontal gridlines labelled with their value."""
    for i in range(1, divisions):
        frac = i / divisions
        y = h - frac * h
        canvas.create_line(0, y, w, y, fill=th.GRID)
        canvas.create_text(3, y - 6, anchor="w", fill=th.FAINT, font=th.F_TINY,
                           text=f"{top * frac:.0f}{unit}")


def polyline(canvas: tk.Canvas, values: Sequence[float], w: int, h: int,
             top: float, colour: str, capacity: int, width: int = 2) -> None:
    """A series right-aligned in a fixed-capacity window.

    Right-aligned so the newest sample is always at the same edge; a series
    that grows from the left makes the whole chart crawl while it fills."""
    if len(values) < 2 or top <= 0:
        return
    step = w / max(capacity - 1, 1)
    offset = capacity - len(values)
    flat = []
    for i, v in enumerate(values):
        flat += [(i + offset) * step, h - min(v / top, 1.0) * h]
    canvas.create_line(*flat, fill=colour, width=width)
