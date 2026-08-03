"""Live: is it running, what does it see, how sure is it.

Three rows, each answering one question. The score bars are the important one -
the argmax alone cannot tell a confident call from a coin toss, and a 60/12
split and a 31/29 split produce exactly the same label on the board.
"""
from __future__ import annotations

import tkinter as tk

from ... import telemetry as T
from .. import theme as th
from .. import widgets as W
from ..state import State

CAPACITY = 240                       # frames of history in the strip charts
SENSOR_MS = 1000.0 / 30.0            # one camera frame at CAMERA_FPS 30


class LivePanel(tk.Frame):
    def __init__(self, parent: tk.Misc, colours: tuple[str, ...]):
        super().__init__(parent, bg=th.BG)
        self.colours = colours

        th.caption(self, "loop period (teal) and emotion inference (amber), "
                         f"last {CAPACITY} frames"
                   ).pack(anchor="w", padx=th.S3, pady=(th.S2, 2))
        self.chart = tk.Canvas(self, height=130, bg=th.PLOT,
                               highlightthickness=0)
        self.chart.pack(fill="x", padx=th.S3)

        legend = tk.Frame(self, bg=th.BG)
        legend.pack(anchor="w", fill="x", padx=th.S3, pady=(th.S3, 2))
        th.caption(legend, "emotion over time, win chance in white"
                   ).pack(side="left", padx=(0, th.S2))
        for name, col in zip(T.EMOTIONS, colours):
            tk.Label(legend, text=name, bg=th.BG, fg=col,
                     font=th.F_TINY).pack(side="left", padx=2)
        self.band = tk.Canvas(self, height=104, bg=th.PLOT, highlightthickness=0)
        self.band.pack(fill="x", padx=th.S3)

        th.caption(self, "score distribution this frame - the gap to the "
                         "runner-up is what makes a label trustworthy"
                   ).pack(anchor="w", padx=th.S3, pady=(th.S3, 2))
        self.bars = tk.Canvas(self, bg=th.PLOT, highlightthickness=0)
        self.bars.pack(fill="both", expand=True, padx=th.S3, pady=(0, th.S3))

    # ----------------------------------------------------------------------
    def refresh(self, st: State) -> None:
        self._draw_chart(st)
        self._draw_band(st)
        self._draw_scores(st)

    def _draw_chart(self, st: State) -> None:
        loop = st.series("loop_us", CAPACITY)
        if not loop:
            W.clear(self.chart, "waiting for telemetry")
            return
        w, h = W.clear(self.chart)
        emo = st.series("emo_us", CAPACITY)
        top = max(max(loop), 1) * 1.15
        W.hgrid(self.chart, w, h, top / 1000.0, "ms")

        # The rules that explain the whole timing story: the loop is quantised
        # by snapshot capture, so it lands on multiples of one camera frame.
        for n in (1, 2, 3, 4):
            ms = n * SENSOR_MS
            if ms * 1000 > top:
                break
            y = h - (ms * 1000 / top) * h
            self.chart.create_line(0, y, w, y, fill=th.FAINT, dash=(2, 4))
            self.chart.create_text(w - 4, y - 6, anchor="e", fill=th.FAINT,
                                   font=th.F_TINY, text=f"{n}x sensor")

        W.polyline(self.chart, loop, w, h, top, th.OK, CAPACITY)
        W.polyline(self.chart, emo, w, h, top, th.WARN, CAPACITY, width=1)

    def _draw_band(self, st: State) -> None:
        cls = st.series("emotion", CAPACITY)
        if not cls:
            W.clear(self.band, "no frames yet")
            return
        w, h = W.clear(self.band)
        step = w / max(CAPACITY - 1, 1)
        offset = CAPACITY - len(cls)
        band_h = h - 24

        # A colour band rather than a line: the value is categorical, and
        # plotting class indices would imply sad sits between happy and
        # surprise, which is not a thing that is true.
        for i, e in enumerate(cls):
            if 0 <= e < len(self.colours):
                x = (i + offset) * step
                self.band.create_rectangle(x, 0, x + step + 1, band_h,
                                           fill=self.colours[e], outline="")
        for pct in (25, 50, 75):
            y = h - (pct / 100.0) * h
            self.band.create_line(0, y, w, y, fill=th.GRID)
            self.band.create_text(3, y - 6, anchor="w", fill=th.FAINT,
                                  font=th.F_TINY, text=f"{pct}%")

        chance = st.series("chance", CAPACITY)
        if len(chance) > 1:
            W.polyline(self.band, chance, w, h, 100, "#ffffff", CAPACITY)
            self.band.create_text(w - 5, 9, anchor="e", fill="#ffffff",
                                  font=th.F_MONO, text=f"chance {chance[-1]}%")

    def _draw_scores(self, st: State) -> None:
        scores = st.scores()
        if not any(scores):
            W.clear(self.bars, "no face in shot")
            return
        w, h = W.clear(self.bars)

        order = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)
        win, runner = order[0], order[1]
        row = h / len(scores)
        label_w, num_w = 76, 46
        span = w - label_w - num_w

        for i, v in enumerate(scores):
            # Fixed class order, never sorted by value: bars that reorder as
            # you watch are unreadable, and position is how you find a class.
            y = i * row
            lead = i == win
            self.bars.create_text(6, y + row / 2, anchor="w",
                                  fill=self.colours[i] if lead else th.DIM,
                                  font=("Consolas", 9,
                                        "bold" if lead else "normal"),
                                  text=T.EMOTIONS[i])
            bw = max(span * (v / 100.0), 1)
            self.bars.create_rectangle(label_w, y + 3, label_w + bw,
                                       y + row - 3,
                                       fill=self.colours[i] if lead else "#38384a",
                                       outline="")
            self.bars.create_text(w - 6, y + row / 2, anchor="e",
                                  fill=th.FG if lead else th.DIM,
                                  font=th.F_MONO, text=f"{v:3d}%")

        margin = scores[win] - scores[runner]
        x0 = label_w + span * (scores[runner] / 100.0)
        x1 = label_w + span * (scores[win] / 100.0)
        colour = th.OK if margin >= 10 else th.BAD
        y0, y1 = win * row + row / 2, runner * row + row / 2
        self.bars.create_line(x1, y0, x1 + 8, y0, x1 + 8, y1, x0, y1,
                              fill=colour, width=1)
        self.bars.create_text(x1 + 12, (y0 + y1) / 2, anchor="w", fill=colour,
                              font=th.F_TINY, text=f"margin {margin}")
