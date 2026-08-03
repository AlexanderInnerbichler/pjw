"""Compare: two captures, side by side, with the difference spelled out.

Built for a question this project has actually been unable to answer: what does
CSV telemetry cost? Record a run with it on and one with it off, load both, and
read the delta rather than guessing from two console summaries taken minutes
apart.

Direction matters and is not uniform - a lower loop time is an improvement, a
lower face coverage is a worse capture - so each metric declares which way is
better and anything ambiguous is left uncoloured rather than guessed.
"""
from __future__ import annotations

import statistics
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import ttk

from ... import provenance, report
from ... import telemetry as T
from .. import theme as th
from .. import widgets as W
from ..state import loop_histogram

#: (row label, how to get it, unit, which direction is an improvement)
METRICS: tuple[tuple[str, str, str, str], ...] = (
    ("frames", "frames", "", ""),
    ("duration", "duration", " s", ""),
    ("face in shot", "face", " %", "higher"),
    ("detect", "det_us", " ms", "lower"),
    ("crop", "crop_us", " ms", "lower"),
    ("classify", "emo_us", " ms", "lower"),
    ("render", "ui_us", " ms", "lower"),
    ("loop", "loop_us", " ms", "lower"),
    ("fps", "fps", "", "higher"),
    ("median margin", "margin", " pts", "higher"),
    ("near-ties", "ties", " %", "lower"),
    ("spins", "spins", "", ""),
    ("wins", "wins", "", ""),
)


def metrics(rows: list[T.Row]) -> dict[str, float]:
    s = T.summarise(rows)
    faces = sum(1 for r in rows if r.get("faces", 0) > 0)
    out: dict[str, float] = {
        "frames": s.frames,
        "duration": s.frames / s.fps if s.fps else 0.0,
        "face": 100.0 * faces / max(s.frames, 1),
        "fps": s.fps,
        "margin": statistics.median(s.margins) if s.margins else 0.0,
        "ties": s.tie_fraction,
        "spins": s.spins,
        "wins": s.wins,
    }
    out.update({k: s.median_us.get(k, 0.0) for k in
                ("det_us", "crop_us", "emo_us", "ui_us", "loop_us")})
    return out


class ComparePanel(tk.Frame):
    def __init__(self, parent: tk.Misc, colours: tuple[str, ...], data_dir: Path):
        super().__init__(parent, bg=th.BG)
        self.colours = colours
        self.data_dir = data_dir
        self.slots: dict[str, tuple[Path, list[T.Row]] | None] = {"A": None,
                                                                 "B": None}
        self.builds: dict[str, str] = {"A": "", "B": ""}
        self.names: dict[str, str] = {"A": "", "B": ""}

        head = tk.Frame(self, bg=th.BG)
        head.pack(fill="x", padx=th.S3, pady=(th.S2, 2))
        self.lbl_a = th.caption(head, "A: nothing loaded", fg=th.OK)
        self.lbl_a.pack(side="left")
        self.lbl_b = th.caption(head, "     B: nothing loaded", fg=th.WARN)
        self.lbl_b.pack(side="left")
        self.btn_export = th.button(head, "Export comparison", self.export)
        self.btn_export.pack(side="right")

        # Loud, because this is a mistake that has already been made: the first
        # comparison run here was between two firmware revisions, and reported
        # a 15 ms delta that mixed a real effect with a measurement change.
        self.banner = tk.Label(self, text="", bg=th.BG, fg=th.BAD,
                               font=th.F_MONO, anchor="w", justify="left")
        self.banner.pack(fill="x", padx=th.S3)

        self.tree = ttk.Treeview(self, columns=("metric", "a", "b", "delta"),
                                 show="headings", style="T.Treeview", height=13)
        for c, wdt in (("metric", 150), ("a", 110), ("b", 110), ("delta", 130)):
            self.tree.heading(c, text=c.upper() if len(c) == 1 else c)
            self.tree.column(c, width=wdt,
                             anchor="w" if c == "metric" else "e")
        self.tree.tag_configure("better", foreground=th.OK)
        self.tree.tag_configure("worse", foreground=th.BAD)
        self.tree.tag_configure("flat", foreground=th.DIM)
        self.tree.pack(fill="x", padx=th.S3, pady=(th.S1, th.S2))

        th.caption(self, "loop period - A teal, B amber"
                   ).pack(anchor="w", padx=th.S3)
        self.hist = tk.Canvas(self, height=130, bg=th.PLOT, highlightthickness=0)
        self.hist.pack(fill="both", expand=True, padx=th.S3, pady=(2, th.S3))

    # ----------------------------------------------------------------------
    def load(self, slot: str, path: Path) -> None:
        rows = T.load(path)
        self.set(slot, path.stem if rows else f"{path.name} (empty)", rows,
                 provenance.read(path).get("image", ""), path)

    def set(self, slot: str, name: str, rows: list[T.Row], build: str,
            path: Path | None = None) -> None:
        """Fill a slot from anything - a whole file or one segment of one.

        Segments are the better comparison where they are available: two
        stretches of a single recording cannot differ by firmware, which is the
        confound the banner below exists to catch between files."""
        self.slots[slot] = (path or Path(name), rows) if rows else None
        self.names[slot] = name
        self.builds[slot] = build
        lbl = self.lbl_a if slot == "A" else self.lbl_b
        prefix = "A: " if slot == "A" else "     B: "
        lbl.config(text=prefix + name
                   + (f"  [{build}]" if build else "  [build unknown]"))
        self.refresh()

    def refresh(self, _st=None) -> None:
        self._check_builds()
        self._fill()
        self._draw()

    def _check_builds(self) -> None:
        """Two captures from different firmware are not comparable.

        Refusing to say so is how a measurement change gets reported as a
        result. Unknown counts as suspect: the archived captures predate
        provenance entirely."""
        if not (self.slots["A"] and self.slots["B"]):
            self.banner.config(text="")
            return
        a, b = self.builds["A"], self.builds["B"]
        if a == b == "segment":
            self.banner.config(
                text="✓ two segments of one recording - same firmware, same "
                     "session, so a difference here is a difference in "
                     "conditions", fg=th.OK)
        elif a and b and a == b:
            self.banner.config(text=f"✓ same firmware image ({a})", fg=th.OK)
        elif a and b:
            self.banner.config(
                text=f"⚠ DIFFERENT FIRMWARE: A={a}  B={b} - differences below "
                     f"mix a real effect with a change in what was measured",
                fg=th.BAD)
        else:
            self.banner.config(
                text="⚠ build unknown for one or both - recorded before "
                     "provenance was written; treat deltas with suspicion",
                fg=th.WARN)

    def _fill(self) -> None:
        for item in self.tree.get_children():
            self.tree.delete(item)
        a, b = self.slots["A"], self.slots["B"]
        if not (a and b):
            self.tree.insert("", "end", values=(
                "load two captures from the Library tab", "", "", ""),
                tags=("flat",))
            return

        ma, mb = metrics(a[1]), metrics(b[1])
        for label, key, unit, better in METRICS:
            va, vb = ma.get(key, 0.0), mb.get(key, 0.0)
            delta = vb - va
            tag = "flat"
            if better and abs(delta) > 1e-9:
                improved = (delta > 0) if better == "higher" else (delta < 0)
                tag = "better" if improved else "worse"
            pct = f"  ({100 * delta / va:+.0f}%)" if va else ""
            self.tree.insert("", "end", tags=(tag,), values=(
                label, f"{va:.2f}{unit}".rstrip(), f"{vb:.2f}{unit}".rstrip(),
                f"{delta:+.2f}{unit}{pct}" if better or delta else "-"))

    def _draw(self) -> None:
        a, b = self.slots["A"], self.slots["B"]
        if not (a and b):
            W.clear(self.hist, "no comparison loaded")
            return
        w, h = W.clear(self.hist)
        base = h - 18
        series = [(a[1], th.OK), (b[1], th.WARN)]
        bins = [loop_histogram([r["loop_us"] for r in rows if r.get("loop_us")])
                for rows, _ in series]
        if not any(bins):
            W.clear(self.hist, "no timing data")
            return
        lo = min(b[0][0] for b in bins if b)
        hi = max(b[-1][0] for b in bins if b) + 2.5
        span = (hi - lo) or 1.0
        top = max((n for bs in bins for _, n in bs), default=1) or 1

        for n in range(1, 6):
            ms = n * 1000.0 / 30.0
            if lo <= ms <= hi:
                x = (ms - lo) / span * w
                self.hist.create_line(x, 0, x, base, fill=th.FAINT, dash=(2, 4))

        for bs, (_, colour) in zip(bins, series):
            pts = []
            for start, n in bs:
                x = (start - lo) / span * w
                pts += [x, base - (n / top) * (base - 10)]
            if len(pts) >= 4:
                self.hist.create_line(*pts, fill=colour, width=2)
        self.hist.create_text(4, h - 6, anchor="w", fill=th.FAINT,
                              font=th.F_TINY, text=f"{lo:.0f}ms")
        self.hist.create_text(w - 4, h - 6, anchor="e", fill=th.FAINT,
                              font=th.F_TINY, text=f"{hi:.0f}ms")

    # ----------------------------------------------------------------------
    def export(self) -> None:
        a, b = self.slots["A"], self.slots["B"]
        if not (a and b):
            return
        ma, mb = metrics(a[1]), metrics(b[1])
        lines = [f"# Comparison: {a[0].stem} vs {b[0].stem}", "",
                 f"*{datetime.now():%Y-%m-%d %H:%M}*", "",
                 f"- **A** `{a[0].name}`", f"- **B** `{b[0].name}`", "",
                 "| metric | A | B | change |", "|---|---|---|---|"]
        for label, key, unit, better in METRICS:
            va, vb = ma.get(key, 0.0), mb.get(key, 0.0)
            note = ""
            if better and abs(vb - va) > 1e-9:
                improved = (vb - va > 0) if better == "higher" else (vb - va < 0)
                note = " better" if improved else " worse"
            lines.append(f"| {label} | {va:.2f}{unit} | {vb:.2f}{unit} | "
                         f"{vb - va:+.2f}{unit}{note} |")
        lines += ["", "Direction is per metric: lower is better for timing, "
                      "higher for face coverage and margin.", ""]

        stem = f"compare_{a[0].stem[:24]}_vs_{b[0].stem[:24]}"
        md = self.data_dir / f"{stem}.md"
        md.write_text("\n".join(lines), encoding="utf-8")
        try:
            self._figure(a, b, self.data_dir / f"{stem}.png")
        except Exception as e:                           # noqa: BLE001
            md.write_text(md.read_text(encoding="utf-8")
                          + f"\n> plot unavailable: {e}\n", encoding="utf-8")
        self.btn_export.config(text=f"exported {md.stem[:28]}")

    def _figure(self, a, b, out: Path) -> None:
        import matplotlib

        matplotlib.use("Agg")          # never the Tk backend - see report.plot
        import matplotlib.pyplot as plt

        fig, ax = plt.subplots(1, 2, figsize=(13, 4.5))
        for (path, rows), colour in ((a, "#4ec9b0"), (b, "#e0a458")):
            loops = [r["loop_us"] / 1000.0 for r in T.steady(rows)
                     if r.get("loop_us")]
            ax[0].hist(loops, bins=40, alpha=0.6, color=colour, label=path.stem)
        for n in (1, 2, 3, 4):
            ax[0].axvline(n * 1000 / 30, color="#888", ls="--", lw=1)
        ax[0].set_xlabel("loop period (ms)  -  dashed lines are whole camera frames")
        ax[0].set_ylabel("frames")
        ax[0].legend(fontsize=8)

        width = 0.38
        for i, ((path, rows), colour) in enumerate(((a, "#4ec9b0"),
                                                    (b, "#e0a458"))):
            s = T.summarise(rows)
            vals = [s.share.get(j, 0.0) for j in range(len(T.EMOTIONS))]
            ax[1].bar([x + i * width for x in range(len(vals))], vals,
                      width=width, color=colour, label=path.stem)
        ax[1].set_xticks([x + width / 2 for x in range(len(T.EMOTIONS))])
        ax[1].set_xticklabels(T.EMOTIONS, rotation=30)
        ax[1].set_ylabel("share of scored frames (%)")
        ax[1].legend(fontsize=8)

        fig.tight_layout()
        fig.savefig(out, dpi=140)
        plt.close(fig)
