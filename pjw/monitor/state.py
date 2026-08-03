"""What the window knows, and the one place statistics are computed.

The monitor used to keep its own running dwell counters, confidence lists and
per-class tallies alongside `telemetry`'s. They disagreed: share was computed
over the last 240 frames while dwell accumulated over the whole session, so two
columns of one table described different windows and nobody could tell.

Now there is a bounded list of rows and `telemetry.summarise`, which is the
same function the offline report uses. The live numbers and the report agree by
construction rather than by inspection.
"""
from __future__ import annotations

import time
from collections.abc import Sequence

from .. import telemetry as T

#: Rows kept in memory. At ~15 fps this is roughly twenty minutes, and the
#: whole point of a long session is the recording, not the live view.
MAXROWS = 20_000

#: Windows offered for the live statistics, in seconds. None means everything.
WINDOWS: tuple[tuple[str, int | None], ...] = (
    ("last 30 s", 30), ("last 2 min", 120), ("last 10 min", 600),
    ("whole session", None),
)


class State:
    """Rows in, statistics out, with the summary cached between refreshes."""

    def __init__(self) -> None:
        self.cols: tuple[str, ...] = T.COLUMNS
        self.rows: list[T.Row] = []
        self.last: T.Row = {}
        self.last_rx: float = 0.0
        self.header_seen = False
        self._cache: tuple[object, T.Stats] | None = None

    # --- ingest -----------------------------------------------------------
    def add_line(self, line: str) -> T.Row | None:
        """Feed one raw line. Returns the row if it was one."""
        if not line:
            return None
        if line.startswith("frame"):
            # The board announces its own layout; trust it over our constant.
            self.cols = tuple(c.strip() for c in line.split(","))
            self.header_seen = True
            return None

        row = T.parse_line(line, self.cols)
        if row is None or "loop_us" not in row:
            return None

        self.rows.append(row)
        if len(self.rows) > MAXROWS:
            del self.rows[:-MAXROWS]
        self.last = row
        self.last_rx = time.time()
        self._cache = None
        return row

    def reset(self) -> None:
        self.rows.clear()
        self.last = {}
        self._cache = None

    # --- views ------------------------------------------------------------
    @property
    def stale(self) -> bool:
        return bool(self.last_rx) and (time.time() - self.last_rx) > 2.0

    def fps(self) -> float:
        """Frames per second implied by the recent loop period."""
        recent = [r["loop_us"] for r in self.rows[-60:] if r.get("loop_us")]
        if not recent:
            return 0.0
        mean_us = sum(recent) / len(recent)
        return 1e6 / mean_us if mean_us else 0.0

    def window(self, seconds: int | None) -> list[T.Row]:
        """The last `seconds` of rows, counted using the measured frame rate.

        Rows carry no wall-clock timestamp, so the count is derived rather than
        filtered. Approximate by construction, which is why the panel that uses
        it says which window it is showing."""
        if seconds is None:
            return self.rows
        fps = self.fps() or 15.0
        return self.rows[-int(seconds * fps):] or self.rows

    def summary(self, seconds: int | None = None) -> T.Stats:
        """Cached `telemetry.summarise` over the chosen window."""
        key = (seconds, len(self.rows))
        if self._cache and self._cache[0] == key:
            return self._cache[1]
        stats = T.summarise(self.window(seconds))
        self._cache = (key, stats)
        return stats

    def series(self, field: str, n: int) -> list[int]:
        return [r.get(field, 0) for r in self.rows[-n:]]

    def scores(self) -> list[int]:
        """The current frame's seven class scores, or zeros."""
        if all(k in self.last for k in T.SCORE_KEYS):
            return [self.last[k] for k in T.SCORE_KEYS]
        return [0] * len(T.EMOTIONS)


def loop_histogram(values: Sequence[int], bin_ms: float = 2.5,
                   limit_ms: float = 150.0) -> list[tuple[float, int]]:
    """(bin start in ms, count), for the timing panel.

    Bins are small enough to resolve clusters one sensor frame apart - the
    whole point of that chart is that they sit 33.3 ms from each other."""
    counts: dict[int, int] = {}
    for us in values:
        ms = us / 1000.0
        if ms > limit_ms:
            continue
        counts[int(ms / bin_ms)] = counts.get(int(ms / bin_ms), 0) + 1
    if not counts:
        return []
    return [(b * bin_ms, counts.get(b, 0))
            for b in range(min(counts), max(counts) + 1)]
