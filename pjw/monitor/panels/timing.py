"""Timing: why the loop is 66 ms when the work takes 29.

The histogram is the argument. Loop times do not spread smoothly - they pile up
on multiples of 33.3 ms, one camera frame at CAMERA_FPS 30, because snapshot
capture makes the superloop wait for the sensor. The rules drawn across the
chart turn that from a squiggle into the explanation.

The bar underneath makes the same point the other way: the stages are drawn to
scale inside the measured period, so the idle wait is the part you can see.
"""
from __future__ import annotations

import tkinter as tk

from .. import theme as th
from .. import widgets as W
from ..state import WINDOWS, State, loop_histogram

SENSOR_MS = 1000.0 / 30.0

STAGES = (("det_us", "detect", "#4ec9b0"), ("crop_us", "crop", "#5a8ad6"),
          ("emo_us", "classify", "#a86fd0"), ("ui_us", "render", "#e0a458"))


class TimingPanel(tk.Frame):
    def __init__(self, parent: tk.Misc):
        super().__init__(parent, bg=th.BG)

        th.caption(self, "loop period distribution. The dashed rules are whole "
                         "camera frames at 30 fps - clusters land on them "
                         "because snapshot capture waits for the sensor, not "
                         "because the work takes that long."
                   ).pack(anchor="w", padx=th.S3, pady=(th.S2, 2))
        self.hist = tk.Canvas(self, height=210, bg=th.PLOT, highlightthickness=0)
        self.hist.pack(fill="x", padx=th.S3)

        th.caption(self, "where one frame goes - stages to scale inside the "
                         "measured period"
                   ).pack(anchor="w", padx=th.S3, pady=(th.S3, 2))
        self.budget = tk.Canvas(self, height=86, bg=th.PLOT,
                                highlightthickness=0)
        self.budget.pack(fill="x", padx=th.S3)

        self.summary = th.caption(self, "", font=th.F_MONO)
        self.summary.pack(anchor="w", padx=th.S3, pady=(th.S3, th.S3))

    def refresh(self, st: State) -> None:
        rows = st.window(None)
        s = st.summary(None)
        self._draw_hist(st, rows)
        self._draw_budget(s)
        if s.frames:
            work = sum(s.median_us[k] for k, _, _ in STAGES)
            loop = s.median_us["loop_us"]
            quanta = loop / SENSOR_MS if loop else 0
            self.summary.config(
                text=f"median loop {loop:.1f} ms = {quanta:.2f} camera frames   |   "
                     f"work {work:.1f} ms   |   waiting {max(loop - work, 0):.1f} ms "
                     f"({100 * max(loop - work, 0) / loop:.0f}% idle)"
                if loop else "")

    def _draw_hist(self, st: State, rows: list) -> None:
        loops = [r["loop_us"] for r in rows if r.get("loop_us")]
        bins = loop_histogram(loops)
        if not bins:
            W.clear(self.hist, "no timing data yet")
            return
        w, h = W.clear(self.hist)
        base = h - 20
        lo = bins[0][0]
        hi = bins[-1][0] + 2.5
        span = (hi - lo) or 1.0
        top = max(n for _, n in bins) or 1

        for n in range(1, 6):
            ms = n * SENSOR_MS
            if not (lo <= ms <= hi):
                continue
            x = (ms - lo) / span * w
            self.hist.create_line(x, 0, x, base, fill=th.FAINT, dash=(2, 4))
            self.hist.create_text(x + 3, 8, anchor="w", fill=th.FAINT,
                                  font=th.F_TINY,
                                  text=f"{n} frame{'s' if n > 1 else ''}"
                                       f"  {ms:.0f}ms")

        bw = w / len(bins)
        for i, (start, n) in enumerate(bins):
            if not n:
                continue
            bh = (n / top) * (base - 16)
            x = (start - lo) / span * w
            self.hist.create_rectangle(x, base - bh, x + max(bw - 1, 1), base,
                                       fill=th.OK, outline="")
        for frac in (0.0, 0.5, 1.0):
            x = frac * w
            self.hist.create_text(min(max(x, 14), w - 14), h - 6, fill=th.FAINT,
                                  font=th.F_TINY, text=f"{lo + frac * span:.0f}ms")

    def _draw_budget(self, s) -> None:
        loop = s.median_us.get("loop_us", 0.0) if s.frames else 0.0
        if not loop:
            W.clear(self.budget, "no frames yet")
            return
        w, h = W.clear(self.budget)
        y0, y1 = 16, 50
        x = 0.0
        for key, name, colour in STAGES:
            ms = s.median_us.get(key, 0.0)
            bw = (ms / loop) * w
            if bw > 0.5:
                self.budget.create_rectangle(x, y0, x + bw, y1, fill=colour,
                                             outline="")
                if bw > 42:
                    self.budget.create_text(x + bw / 2, (y0 + y1) / 2,
                                            fill="#16161c", font=th.F_TINY,
                                            text=f"{name} {ms:.1f}")
            x += bw
        if x < w:
            self.budget.create_rectangle(x, y0, w, y1, fill=th.CARD_HI,
                                         outline="")
            self.budget.create_text((x + w) / 2, (y0 + y1) / 2, fill=th.DIM,
                                    font=th.F_TINY,
                                    text=f"waiting for the sensor "
                                         f"{loop - sum(s.median_us.get(k, 0) for k, _, _ in STAGES):.1f} ms")
        self.budget.create_text(0, 8, anchor="w", fill=th.FAINT, font=th.F_TINY,
                                text="0")
        self.budget.create_text(w, 8, anchor="e", fill=th.FAINT, font=th.F_TINY,
                                text=f"{loop:.1f} ms")
        for n in (1, 2, 3):
            ms = n * SENSOR_MS
            if ms >= loop:
                break
            xq = ms / loop * w
            self.budget.create_line(xq, y0 - 4, xq, y1 + 4, fill=th.FG,
                                    dash=(2, 3))
