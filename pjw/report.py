"""Turning one capture into report artefacts.

    <name>.csv   the raw rows, exactly as recorded
    <name>.md    summary tables
    <name>.png   four plots

The raw CSV is never rewritten. A number in a report has to be reproducible
from the file sitting next to it, and it cannot be if the analysis has already
edited it.

All statistics come from `telemetry`, which is tested; this module only formats.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from . import telemetry as T

EMO_COLOURS = ("#e0575b", "#a86fd0", "#8e7cc3", "#4ec9b0",
               "#5a8ad6", "#e0a458", "#6f6f7d")


def markdown(rows: list[T.Row], label: str, csv_name: str,
             meta: dict[str, str] | None = None) -> str:
    s = T.summarise(rows)
    seen = T.usable(rows)
    faces = sum(1 for r in rows if r.get("faces", 0) > 0)
    L = [f"# Experiment: {label}", "",
         f"*{datetime.now():%Y-%m-%d %H:%M}*  |  raw data: `{csv_name}`", ""]
    if meta:
        # Named first, because every number below is only meaningful with it.
        L += ["## Provenance", "", "| | |", "|---|---|"]
        L += [f"| {k} | `{v}` |" for k, v in meta.items() if k != "label"]
        if "dirty" in meta.get("commit", ""):
            L += ["", "> Recorded from a working tree with uncommitted "
                  "changes; the commit alone does not identify this build."]
        L.append("")
    L += ["## Run", "", "| | |", "|---|---|",
          f"| frames | {s.frames} |"]
    if s.fps:
        L.append(f"| duration | {s.frames / s.fps:.0f} s (at {s.fps:.1f} fps) |")
    L += [f"| face in shot | {100.0 * faces / max(s.frames, 1):.0f}% of frames |",
          f"| above the confidence gate | {100.0 * len(seen) / max(s.frames, 1):.0f}% |",
          "",
          "## Timing (median ms)", "", "| stage | ms |", "|---|---|",
          f"| detector | {s.median_us['det_us']:.2f} |",
          f"| crop | {s.median_us['crop_us']:.2f} |",
          f"| emotion | {s.median_us['emo_us']:.2f} |",
          f"| render | {s.median_us['ui_us']:.2f} |",
          f"| **loop** | **{s.median_us['loop_us']:.2f}** |", ""]
    if s.celebrations:
        L += [f"> {s.celebrations} win-celebration frame(s) excluded; they block "
              f"the loop for ~900 ms by design.", ""]

    if s.share:
        L += ["## Emotion", "",
              "| class | share | mean score | mean conf | mean dwell (frames) |",
              "|---|---|---|---|---|"]
        for i, name in enumerate(T.EMOTIONS):
            if i not in s.share:
                continue
            L.append(f"| {name} | {s.share[i]:.1f}% | "
                     f"{s.mean_score.get(i, 0):.1f} | {s.conf[i]:.0f}% | "
                     f"{s.dwell.get(i, 0):.1f} |")
        L.append("")

    if s.margins:
        import statistics
        L += ["## Decisiveness", "",
              f"Winner-to-runner-up margin: **median "
              f"{statistics.median(s.margins):.0f} points**, and "
              f"**{s.tie_fraction:.0f}%** of calls came within 10 points of a tie.",
              "",
              "A label is only as trustworthy as its margin. This is the figure "
              "behind driving the game from a binary smile / not-smile test "
              "rather than a seven-way one.", ""]

    if s.chance:
        L += ["## Game", "", "| | |", "|---|---|",
              f"| win chance | {min(s.chance)}% to {max(s.chance)}%, "
              f"ended {s.chance[-1]}% |", f"| spins | {s.spins} |"]
        if s.spins:
            import statistics
            L += [f"| wins | {s.wins} ({100.0 * s.wins / s.spins:.1f}% observed) |",
                  f"| expected | {statistics.mean(s.chance):.1f}% from the mean "
                  f"chance |"]
        L.append("")
    return "\n".join(L)


#: Screen figures are for looking at now; paper figures go in a document that
#: is printed, where a dark background and a sans stack are both wrong.
PAPER = {
    "figure.facecolor": "white", "axes.facecolor": "white",
    "font.family": "serif", "font.size": 10, "axes.grid": True,
    "grid.alpha": 0.3, "axes.spines.top": False, "axes.spines.right": False,
    "savefig.bbox": "tight",
}


def plot(rows: list[T.Row], label: str, out: Path, style: str = "screen") -> None:
    import matplotlib
    matplotlib.use("Agg")        # never touch Tk - this may run inside the monitor
    import matplotlib.pyplot as plt
    import statistics

    if style == "paper":
        plt.rcParams.update(PAPER)

    seen = T.usable(rows)
    fig, ax = plt.subplots(2, 2, figsize=(13, 8))
    fig.suptitle(f"STM32N6 two-stage FER - {label}", fontsize=13)

    a = ax[0][0]
    for i, r in enumerate(rows):
        e = r.get("emotion", -1)
        if e >= 0:
            a.axvspan(i, i + 1, color=EMO_COLOURS[e], lw=0)
    a.set_xlim(0, max(len(rows), 1)); a.set_ylim(0, 1); a.set_yticks([])
    a.set_xlabel("frame")
    a.set_title("emotion over time (gaps = no usable face)")
    if rows and "chance" in rows[0]:
        b = a.twinx()
        b.plot([r["chance"] for r in rows], color="black", lw=1.4)
        b.set_ylim(0, 100); b.set_ylabel("win chance %")

    a = ax[0][1]
    if T.has_scores(rows) and seen:
        vals = [statistics.mean(r[k] for r in seen) for k in T.SCORE_KEYS]
        a.bar(T.EMOTIONS, vals, color=EMO_COLOURS)
        a.set_ylabel("mean score"); a.set_title("mean score per class")
        a.tick_params(axis="x", rotation=30)
    else:
        a.set_title("mean score per class (not in this capture)")

    a = ax[1][0]
    m = T.margins(seen)
    if m:
        a.hist(m, bins=20, color="#4ec9b0", edgecolor="#1e1e24")
        a.axvline(10, color="#e0575b", ls="--", lw=1.5, label="10-point tie zone")
        a.legend()
        a.set_xlabel("winner minus runner-up (points)")
        a.set_ylabel("frames"); a.set_title("decisiveness")

    a = ax[1][1]
    runs = T.dwell(rows)
    if runs:
        keys = sorted(runs)
        a.boxplot([runs[k] for k in keys], tick_labels=[T.EMOTIONS[k] for k in keys])
        a.set_ylabel("consecutive frames"); a.tick_params(axis="x", rotation=30)
        a.set_title("dwell - how long a label survives before switching")

    fig.tight_layout()
    fig.savefig(out, dpi=140)
    plt.close(fig)
    if style == "paper":
        plt.rcdefaults()         # a process-wide setting; do not leak it


def write_markdown(csv_path: Path, label: str) -> Path:
    """The summary alone - no figures, no matplotlib import.

    Split out because the monitor used to draw a four-panel figure every time
    a recording stopped, which costs an import and several seconds whether or
    not anyone wanted a picture."""
    from . import provenance

    rows = T.load(csv_path)
    if not rows:
        raise ValueError(f"no usable rows in {csv_path}")
    md = csv_path.with_suffix(".md")
    md.write_text(markdown(rows, label, csv_path.name,
                           provenance.read(csv_path)), encoding="utf-8")
    return md


def analyse(csv_path: Path, label: str, style: str = "screen") -> list[Path]:
    """Summary and figures. Figures are now an explicit request."""
    md = write_markdown(csv_path, label)
    written = [md]
    try:
        out = csv_path.with_suffix(".svg" if style == "paper" else ".png")
        plot(T.load(csv_path), label, out, style=style)
        written.append(out)
    except Exception as e:                       # noqa: BLE001
        md.write_text(md.read_text(encoding="utf-8")
                      + f"\n> plots unavailable: {e}\n", encoding="utf-8")
    return written


def print_summary(rows: list[T.Row]) -> None:
    """The console version, for `pjw capture`."""
    from . import shell
    import statistics

    s = T.summarise(rows)
    if not s.frames:
        return

    shell.head("timing (median ms)")
    print(f"  {'det':>8} {'crop':>8} {'emo':>8} {'ui':>8} {'loop':>8} {'fps':>7}")
    m = s.median_us
    print(f"  {m['det_us']:>8.2f} {m['crop_us']:>8.2f} {m['emo_us']:>8.2f} "
          f"{m['ui_us']:>8.2f} {m['loop_us']:>8.2f} {s.fps:>7.2f}")
    if s.celebrations:
        shell.note(f"{s.celebrations} celebration frame(s) excluded (~900 ms each)")

    if s.share:
        shell.head("emotion (frames above the confidence gate)")
        for i, name in enumerate(T.EMOTIONS):
            if i in s.share:
                print(f"  {name:<9} {s.share[i]:5.1f}%  conf {s.conf[i]:3.0f}%  "
                      f"dwell {s.dwell.get(i, 0):4.1f}  "
                      f"{'#' * int(s.share[i] / 2.5)}")

    if s.margins:
        shell.head("decisiveness")
        shell.note("a label is only as good as its margin over the runner-up")
        print(f"  median margin {statistics.median(s.margins):.0f} points, "
              f"{s.tie_fraction:.0f}% of calls within 10 of a tie")

    if s.chance:
        shell.head("game")
        print(f"  win chance   {min(s.chance)}% .. {max(s.chance)}% "
              f"(ended {s.chance[-1]}%)")
        if s.spins:
            print(f"  spins {s.spins}, wins {s.wins} = "
                  f"{100.0 * s.wins / s.spins:.1f}% observed vs "
                  f"{statistics.mean(s.chance):.1f}% expected")
