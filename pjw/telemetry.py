"""The telemetry schema, and everything that reads it.

THIS IS THE ONE PLACE THAT KNOWS WHAT A ROW LOOKS LIKE.

It used to be three: the firmware's printf header, a tuple in the CLI, and
another in the report generator. They drifted, twice, and both times the tool
reported wrong numbers with total confidence - once labelling `ui_us` as
`loop_us`, which put "29 ms loops, 33 fps" in front of a reader when the board
was doing 71 ms and 14 fps.

Rows are matched against the header the board emits, by NAME. `COLUMNS` is only
the fallback for a capture that started mid-stream and never saw one.
"""
from __future__ import annotations

import statistics
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

EMOTIONS = ("angry", "disgust", "fear", "happy", "sad", "surprise", "neutral")
SCORE_KEYS = tuple("s_" + e for e in EMOTIONS)

COLUMNS = (
    "frame", "faces", "det_us", "crop_us", "emo_us", "ui_us", "loop_us",
    "fps_x100", "emotion", "conf", "chance", "spins", "wins", *SCORE_KEYS,
)

#: A win celebration blocks the superloop for ~900 ms by design. Averaging
#: those in describes nothing anyone can act on, so they are counted, not mixed.
CELEBRATION_US = 200_000

Row = dict[str, int]


def parse_line(line: str, columns: tuple[str, ...] = COLUMNS) -> Row | None:
    """One row, or None if it does not fit the schema exactly.

    The width must match. A serial capture contains truncated lines - the
    archived sessions each hold six 5-field fragments among 357 good rows - and
    a short row is corruption, not an older format. Mapping one onto the leading
    columns would turn a fragment into a measurement reading zero microseconds.
    Older schemas are handled in `load`, which works out the width once for the
    whole file rather than guessing per line."""
    parts = line.strip().split(",")
    if len(parts) != len(columns):
        return None
    try:
        return {k: int(v) for k, v in zip(columns, parts)}
    except ValueError:
        return None


def _infer_columns(body: list[str]) -> tuple[str, ...]:
    """Schema for a capture that never printed a header.

    Recording usually starts mid-stream, so the header is often missing, and the
    older sessions predate the score fields entirely. Columns have only ever
    been appended, so an older capture is a prefix of the current schema and its
    width identifies it. The width is taken as the MODE, not the maximum or the
    first row: a capture is a mixture of good rows and a handful of truncated
    ones, and only the commonest width describes the firmware that wrote it."""
    if not body:
        return COLUMNS
    widths = Counter(len(line.split(",")) for line in body)
    width = widths.most_common(1)[0][0]
    return COLUMNS[:width] if width <= len(COLUMNS) else COLUMNS


def load(path: Path) -> list[Row]:
    """Rows from a capture, trusting the board's own header when present."""
    lines = [ln.strip() for ln in Path(path).read_text(errors="replace").splitlines()]
    # `#` lines are the provenance block - see provenance.py. Dropped here
    # explicitly rather than left to fail parsing, so they cannot skew the
    # width inference below.
    lines = [ln for ln in lines
             if ln and not ln.startswith("win_anim") and not ln.startswith("#")]

    header = next((ln for ln in lines if ln.startswith("frame")), None)
    body = [ln for ln in lines if not ln.startswith("frame")]
    columns = (tuple(c.strip() for c in header.split(","))
               if header else _infer_columns(body))

    return [row for row in (parse_line(ln, columns) for ln in body) if row]


def steady(rows: list[Row]) -> list[Row]:
    """Rows excluding win celebrations - see CELEBRATION_US."""
    return [r for r in rows if r.get("ui_us", 0) <= CELEBRATION_US]


def usable(rows: list[Row]) -> list[Row]:
    """Rows where a face cleared the confidence gate."""
    return [r for r in rows if r.get("emotion", -1) >= 0]


def has_scores(rows: list[Row]) -> bool:
    return bool(rows) and all(k in rows[0] for k in SCORE_KEYS)


def dwell(rows: list[Row]) -> dict[int, list[int]]:
    """Consecutive frames each label survives before the argmax moves.

    The number that quantifies flicker. A class with a large share but a dwell
    of one or two frames is not a stable reading of anything - it is the argmax
    alternating between classes the model cannot separate, which no single
    "current emotion" readout can show."""
    runs: dict[int, list[int]] = {}
    cur, n = None, 0
    for r in rows:
        e = r.get("emotion", -1)
        if e == cur:
            n += 1
            continue
        if cur is not None and cur >= 0:
            runs.setdefault(cur, []).append(n)
        cur, n = e, 1
    if cur is not None and cur >= 0:
        runs.setdefault(cur, []).append(n)
    return runs


def margins(rows: list[Row]) -> list[int]:
    """Winner minus runner-up, per frame. A label is only as good as its margin."""
    out = []
    for r in rows:
        if not all(k in r for k in SCORE_KEYS):
            continue
        v = sorted((r[k] for k in SCORE_KEYS), reverse=True)
        out.append(v[0] - v[1])
    return out


def events(rows: list[Row]) -> dict[str, list[int]]:
    """Row indices where the player spun, and where they won.

    `spins` and `wins` are cumulative counters, so an event is where one goes
    up. A counter going *down* means the board was reset mid-capture; that is
    not an event and must not be counted as one, or a reboot would read as
    hundreds of spins."""
    out: dict[str, list[int]] = {"spin": [], "win": []}
    prev: dict[str, int] = {}
    for i, r in enumerate(rows):
        for key, name in (("spins", "spin"), ("wins", "win")):
            if key not in r:
                continue
            value = r[key]
            if key in prev and value > prev[key]:
                out[name].append(i)
            prev[key] = value
    return out


@dataclass
class Spin:
    """One press of the button, and what the machine did about it."""

    index: int
    chance: int             # the odds actually used, in percent
    won: bool
    emotion: int            # -1 when no face cleared the gate
    conf: int


def spins(rows: list[Row]) -> list[Spin]:
    """Every spin, with the odds and the face that were in play at the time.

    The chance in a spin's own row is the value that spin was played at: the
    firmware adjusts it *after* resolving, so it only changes on the following
    row. Wins land on the same row as the spin that earned them. Both were
    checked against a real capture rather than assumed."""
    ev = events(rows)
    wins = set(ev["win"])
    out = []
    for i in ev["spin"]:
        r = rows[i]
        out.append(Spin(index=i, chance=r.get("chance", 0), won=i in wins,
                        emotion=r.get("emotion", -1), conf=r.get("conf", 0)))
    return out


def wilson(hits: int, total: int, z: float = 1.96) -> tuple[float, float]:
    """A 95% confidence interval for a proportion, as percentages.

    Present because this project will always have a small number of spins, and
    "2 wins in 19" is not evidence of a 10.5% win rate - it is consistent with
    anything from about 3% to 33%. Wilson rather than the normal approximation,
    which is badly wrong at small n and near 0 or 1."""
    if total <= 0:
        return 0.0, 0.0
    p = hits / total
    denom = 1 + z * z / total
    centre = (p + z * z / (2 * total)) / denom
    margin = z * ((p * (1 - p) / total + z * z / (4 * total * total)) ** 0.5) / denom
    return 100.0 * max(centre - margin, 0.0), 100.0 * min(centre + margin, 1.0)


def runner_up_pairs(rows: list[Row]) -> dict[tuple[int, int], int]:
    """How often each (winner, runner-up) pair occurs.

    There is no ground truth on the board, so a confusion matrix is impossible.
    This is the closest honest thing: not which classes the model gets wrong,
    but which ones it cannot separate. A pair that dominates is two classes the
    network is repeatedly torn between, which is a statement about the model
    rather than about any individual frame."""
    pairs: dict[tuple[int, int], int] = {}
    for r in rows:
        if not all(k in r for k in SCORE_KEYS):
            continue
        ranked = sorted(range(len(EMOTIONS)), key=lambda i: r[SCORE_KEYS[i]],
                        reverse=True)
        key = (ranked[0], ranked[1])
        pairs[key] = pairs.get(key, 0) + 1
    return pairs


@dataclass
class Stats:
    frames: int
    celebrations: int
    median_us: dict[str, float]
    share: dict[int, float]
    conf: dict[int, float]
    mean_score: dict[int, float]
    dwell: dict[int, float]
    margins: list[int]
    chance: list[int]
    spins: int
    wins: int

    @property
    def fps(self) -> float:
        loop = self.median_us.get("loop_us", 0.0)
        return 1000.0 / loop if loop else 0.0

    @property
    def tie_fraction(self) -> float:
        """Share of calls within ten points of a tie."""
        if not self.margins:
            return 0.0
        return 100.0 * sum(1 for m in self.margins if m < 10) / len(self.margins)


def summarise(rows: list[Row]) -> Stats:
    calm = steady(rows)
    seen = usable(rows)
    runs = dwell(rows)
    med = {k: (statistics.median([r.get(k, 0) for r in calm]) / 1000.0 if calm else 0.0)
           for k in ("det_us", "crop_us", "emo_us", "ui_us", "loop_us")}

    share, conf, score = {}, {}, {}
    for i in range(len(EMOTIONS)):
        hits = [r for r in seen if r["emotion"] == i]
        if not hits:
            continue
        share[i] = 100.0 * len(hits) / len(seen)
        conf[i] = statistics.mean(r.get("conf", 0) for r in hits)
        if has_scores(seen):
            score[i] = statistics.mean(r[SCORE_KEYS[i]] for r in seen)

    chance = [r["chance"] for r in rows if "chance" in r]
    spins = wins = 0
    if rows and "spins" in rows[0]:
        spins = rows[-1]["spins"] - rows[0]["spins"]
        wins = rows[-1]["wins"] - rows[0]["wins"]

    return Stats(
        frames=len(rows),
        celebrations=len(rows) - len(calm),
        median_us=med,
        share=share,
        conf=conf,
        mean_score=score,
        dwell={k: statistics.mean(v) for k, v in runs.items() if v},
        margins=margins(seen),
        chance=chance,
        spins=spins,
        wins=wins,
    )
