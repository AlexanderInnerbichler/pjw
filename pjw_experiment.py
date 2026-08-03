#!/usr/bin/env python3
"""
Experiment analysis for the STM32N6 FER telemetry.

Turns one recorded run into three artefacts that can go straight into the
thesis:

    exp_<label>_<stamp>.csv   the raw rows, header included, nothing dropped
    exp_<label>_<stamp>.md    a summary table
    exp_<label>_<stamp>.png   four plots

Callable from the monitor when an experiment is stopped, or on its own over
any capture:

    python tools/pjw_experiment.py docs/data/some_capture.csv "bright light"

The raw CSV is written verbatim and never rewritten by the analysis. If a
number in the report is ever questioned it has to be reproducible from the file
that sits next to it, which it cannot be if the analysis has already touched it.
"""
from __future__ import annotations

import statistics
import sys
from datetime import datetime
from pathlib import Path

EMO_NAMES = ("angry", "disgust", "fear", "happy", "sad", "surprise", "neutral")
EMO_COLS = ("#e0575b", "#a86fd0", "#8e7cc3", "#4ec9b0",
            "#5a8ad6", "#e0a458", "#6f6f7d")
SCORE_KEYS = tuple("s_" + n for n in EMO_NAMES)

DEFAULT_COLS = ("frame faces det_us crop_us emo_us ui_us loop_us fps_x100 "
                "emotion conf chance spins wins").split() + list(SCORE_KEYS)

# A win celebration blocks the superloop by design and lands as one ~900 ms
# ui_us sample. Averaging those in describes nothing anyone can act on.
CELEBRATION_US = 200_000


def load(path: Path) -> list[dict]:
    rows, cols = [], None
    for line in path.read_text(errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("win_anim"):
            continue
        if line.startswith("frame"):
            cols = [c.strip() for c in line.split(",")]
            continue
        parts = line.split(",")
        use = cols if cols and len(cols) == len(parts) else DEFAULT_COLS
        if len(parts) != len(use):
            continue
        try:
            rows.append({k: int(v) for k, v in zip(use, parts)})
        except ValueError:
            continue
    return rows


def dwell_runs(rows: list[dict]) -> dict[int, list[int]]:
    """Consecutive frames each label survives before the argmax moves.

    This is the number that quantifies flicker. A label with a high share but a
    dwell of one or two frames is not a stable reading of anything - it is the
    argmax alternating between classes the model cannot separate."""
    runs: dict[int, list[int]] = {}
    cur, n = None, 0
    for r in rows:
        e = r.get("emotion", -1)
        if e == cur:
            n += 1
        else:
            if cur is not None and cur >= 0:
                runs.setdefault(cur, []).append(n)
            cur, n = e, 1
    if cur is not None and cur >= 0:
        runs.setdefault(cur, []).append(n)
    return runs


def margins(rows: list[dict]) -> list[int]:
    out = []
    for r in rows:
        if not all(k in r for k in SCORE_KEYS):
            continue
        v = sorted((r[k] for k in SCORE_KEYS), reverse=True)
        out.append(v[0] - v[1])
    return out


def summarise(rows: list[dict], label: str, csv_name: str) -> str:
    seen = [r for r in rows if r.get("emotion", -1) >= 0]
    runs = dwell_runs(rows)
    marg = margins(seen)
    normal = [r for r in rows if r.get("ui_us", 0) <= CELEBRATION_US]
    med = lambda k, src=normal: statistics.median([r.get(k, 0) for r in src]) / 1000

    L = [f"# Experiment: {label}", "",
         f"*{datetime.now():%Y-%m-%d %H:%M}*  |  raw data: `{csv_name}`", ""]

    fps = 1000 / med("loop_us") if normal and med("loop_us") else 0
    L += ["## Run", "",
          "| | |", "|---|---|",
          f"| frames | {len(rows)} |",
          f"| duration | {len(rows) / fps:.0f} s (at {fps:.1f} fps) |" if fps else "",
          f"| face in shot | {100.0 * sum(1 for r in rows if r.get('faces', 0) > 0) / max(len(rows), 1):.0f}% of frames |",
          f"| usable (above confidence gate) | {100.0 * len(seen) / max(len(rows), 1):.0f}% of frames |",
          ""]

    L += ["## Timing (median ms)", "",
          "| stage | ms |", "|---|---|",
          f"| detector | {med('det_us'):.2f} |",
          f"| crop | {med('crop_us'):.2f} |",
          f"| emotion | {med('emo_us'):.2f} |",
          f"| render | {med('ui_us'):.2f} |",
          f"| **loop** | **{med('loop_us'):.2f}** |", ""]
    n_big = len(rows) - len(normal)
    if n_big:
        L += [f"> {n_big} win-celebration frame(s) excluded; they block the loop "
              f"for ~900 ms by design.", ""]

    L += ["## Emotion", "",
          "| class | share | mean score | mean conf | mean dwell (frames) |",
          "|---|---|---|---|---|"]
    for i, name in enumerate(EMO_NAMES):
        n = sum(1 for r in seen if r["emotion"] == i)
        if not n:
            continue
        sc = (statistics.mean(r[SCORE_KEYS[i]] for r in seen)
              if all(k in seen[0] for k in SCORE_KEYS) else 0)
        cf = statistics.mean(r["conf"] for r in seen if r["emotion"] == i)
        dw = statistics.mean(runs.get(i, [0]))
        L.append(f"| {name} | {100.0 * n / len(seen):.1f}% | {sc:.1f} | "
                 f"{cf:.0f}% | {dw:.1f} |")
    L.append("")

    if marg:
        tight = 100.0 * sum(1 for m in marg if m < 10) / len(marg)
        L += ["## Decisiveness", "",
              f"Winner-to-runner-up margin: **median {statistics.median(marg):.0f} "
              f"points**, and **{tight:.0f}%** of calls came within 10 points of a tie.", "",
              "A label is only as trustworthy as its margin. This is the figure "
              "behind the decision to drive the game from a binary "
              "smile / not-smile test rather than a seven-way one.", ""]

    if "chance" in rows[0]:
        ch = [r["chance"] for r in rows]
        spins = rows[-1].get("spins", 0) - rows[0].get("spins", 0)
        wins = rows[-1].get("wins", 0) - rows[0].get("wins", 0)
        L += ["## Game", "", "| | |", "|---|---|",
              f"| win chance | {min(ch)}% to {max(ch)}%, ended {ch[-1]}% |",
              f"| spins | {spins} |"]
        if spins:
            L += [f"| wins | {wins} ({100.0 * wins / spins:.1f}% observed) |",
                  f"| expected | {statistics.mean(ch):.1f}% from the mean chance |"]
        L.append("")
    return "\n".join(x for x in L if x is not None)


def plot(rows: list[dict], label: str, out: Path):
    import matplotlib
    matplotlib.use("Agg")          # never touch Tk - we may be inside a Tk app
    import matplotlib.pyplot as plt

    seen = [r for r in rows if r.get("emotion", -1) >= 0]
    has_scores = rows and all(k in rows[0] for k in SCORE_KEYS)

    fig, ax = plt.subplots(2, 2, figsize=(13, 8))
    fig.suptitle(f"STM32N6 two-stage FER - {label}", fontsize=13)

    a = ax[0][0]
    for i, r in enumerate(rows):
        e = r.get("emotion", -1)
        if e >= 0:
            a.axvspan(i, i + 1, color=EMO_COLS[e], lw=0)
    a.set_xlim(0, len(rows)); a.set_ylim(0, 1); a.set_yticks([])
    a.set_xlabel("frame"); a.set_title("emotion over time (gaps = no usable face)")
    if "chance" in (rows[0] if rows else {}):
        b = a.twinx()
        b.plot([r["chance"] for r in rows], color="black", lw=1.4)
        b.set_ylim(0, 100); b.set_ylabel("win chance %")

    a = ax[0][1]
    if has_scores and seen:
        vals = [statistics.mean(r[k] for r in seen) for k in SCORE_KEYS]
        a.bar(EMO_NAMES, vals, color=EMO_COLS)
        a.set_ylabel("mean score"); a.set_title("mean score per class")
        a.tick_params(axis="x", rotation=30)
    else:
        a.set_title("mean score per class (no score columns)")

    a = ax[1][0]
    m = margins(seen)
    if m:
        a.hist(m, bins=20, color="#4ec9b0", edgecolor="#1e1e24")
        a.axvline(10, color="#e0575b", ls="--", lw=1.5, label="10-point tie zone")
        a.legend(); a.set_xlabel("winner minus runner-up (points)")
        a.set_ylabel("frames"); a.set_title("decisiveness")

    a = ax[1][1]
    runs = dwell_runs(rows)
    if runs:
        names = [EMO_NAMES[i] for i in sorted(runs)]
        a.boxplot([runs[i] for i in sorted(runs)], labels=names, vert=True)
        a.set_ylabel("consecutive frames"); a.tick_params(axis="x", rotation=30)
        a.set_title("dwell - how long a label survives before switching")

    fig.tight_layout()
    fig.savefig(out, dpi=140)
    plt.close(fig)


def analyse(csv_path: Path, label: str) -> list[Path]:
    rows = load(csv_path)
    if not rows:
        raise ValueError(f"no usable rows in {csv_path}")
    md = csv_path.with_suffix(".md")
    png = csv_path.with_suffix(".png")
    md.write_text(summarise(rows, label, csv_path.name), encoding="utf-8")
    written = [md]
    try:
        plot(rows, label, png)
        written.append(png)
    except Exception as e:                          # noqa: BLE001
        md.write_text(md.read_text(encoding="utf-8")
                      + f"\n> plots unavailable: {e}\n", encoding="utf-8")
    return written


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    p = Path(sys.argv[1])
    lbl = sys.argv[2] if len(sys.argv) > 2 else p.stem
    for f in analyse(p, lbl):
        print("wrote", f)
