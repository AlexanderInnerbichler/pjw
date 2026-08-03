"""What the window knows: rows, a cursor into them, and where they came from.

THE CURSOR IS THE WHOLE DESIGN. Every panel asks for "now" and for the window
leading up to it, and neither knows that "now" is a movable index rather than
the newest row. That is what makes scrubbing work without a second rendering
path, and it is why replay no longer needs a thread re-streaming a file it
could simply have read.

Statistics are `telemetry.summarise`, the same function the offline report
uses. The monitor used to keep its own running dwell and share counters that
disagreed with it - share over the last 240 frames, dwell over the whole
session - so two columns of one table described different windows.
"""
from __future__ import annotations

import time
from collections.abc import Sequence
from pathlib import Path

from .. import provenance
from .. import telemetry as T

#: Rows kept while live. At ~15 fps this is roughly twenty minutes, and the
#: point of a long session is the recording, not the live view.
MAXROWS = 20_000

#: Windows offered for the live statistics, in seconds. None means everything.
WINDOWS: tuple[tuple[str, int | None], ...] = (
    ("last 30 s", 30), ("last 2 min", 120), ("last 10 min", 600),
    ("whole session", None),
)

LIVE, OFFLINE, FILE = "live", "offline", "file"


class State:
    def __init__(self) -> None:
        self.cols: tuple[str, ...] = T.COLUMNS
        self.rows: list[T.Row] = []
        self.meta: dict[str, str] = {}
        self.marks: list[tuple[int, str]] = []
        self.source_name = ""
        self.mode = OFFLINE

        #: Index of the frame being displayed.
        self.cursor = 0
        #: While true the cursor is dragged along by arriving rows. Scrubbing
        #: back clears it; the board keeps streaming into `rows` regardless.
        self.following = True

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
            drop = len(self.rows) - MAXROWS
            del self.rows[:drop]
            self.cursor = max(0, self.cursor - drop)
        if self.following:
            self.cursor = len(self.rows) - 1
        self.last_rx = time.time()
        self._cache = None
        return row

    def load_file(self, path: Path) -> int:
        """Replace everything with a capture from disk. Returns rows loaded."""
        rows = T.load(path)
        if not rows:
            raise ValueError(f"no usable rows in {Path(path).name}")
        self.rows = rows
        self.meta = provenance.read(path)
        self.marks = provenance.marks(path)
        self.source_name = Path(path).name
        self.cols = T.COLUMNS
        self.mode = FILE
        # Parked at the END, not the start. Every window ends at the cursor, so
        # opening at row 0 meant Spins, Confusion and Timing all showed an
        # empty capture until you scrubbed to the far side - a file with 19
        # spins in it reported "no spins yet". At the end you see the whole
        # thing, scrubbing back narrows it, and play rewinds.
        self.cursor = len(rows) - 1
        self.following = False
        self.last_rx = 0.0
        self._cache = None
        return len(rows)

    def reset(self) -> None:
        self.rows.clear()
        self.meta = {}
        self.marks = []
        self.cursor = 0
        self.following = True
        self._cache = None

    def mark_indices(self) -> list[int]:
        """Markers as row positions rather than frame numbers.

        A marker records the board's frame counter, which does not start at
        zero - it is whatever the firmware had reached when recording began -
        so it has to be looked up rather than used as an index."""
        if not (self.marks and self.rows):
            return []
        by_frame = {r.get("frame"): i for i, r in enumerate(self.rows)}
        out = []
        for frame, _note in self.marks:
            if frame in by_frame:
                out.append(by_frame[frame])
        return out

    def segments(self) -> list[tuple[int, int, str]]:
        """(start, end, label) for each stretch between markers.

        A marker means "conditions changed here", so the rows between two of
        them are one condition. This is what makes a within-session comparison
        possible - bright light against dim in a single recording - which is
        worth more than two recordings, because two recordings can differ by
        firmware and this cannot."""
        cuts = sorted(set(self.mark_indices()))
        if not (cuts and self.rows):
            return []
        labels = {i: n for i, n in zip(self.mark_indices(),
                                       (n for _f, n in self.marks))}
        bounds = [0, *cuts, self.total]
        out = []
        for start, end in zip(bounds, bounds[1:]):
            if end - start < 2:
                continue
            out.append((start, end, labels.get(start, "start")))
        return out

    def segment_at(self, index: int) -> tuple[int, int, str] | None:
        for start, end, label in self.segments():
            if start <= index < end:
                return start, end, label
        return None

    def mark_near(self, index: int, tolerance: int = 3) -> str:
        """The note for a marker at or near a row, for the readout."""
        for pos, (_frame, note) in zip(self.mark_indices(), self.marks):
            if abs(pos - index) <= tolerance:
                return note
        return ""

    # --- the cursor -------------------------------------------------------
    @property
    def total(self) -> int:
        return len(self.rows)

    @property
    def current(self) -> T.Row:
        """The row being displayed. Empty before anything arrives."""
        if not self.rows:
            return {}
        return self.rows[min(self.cursor, len(self.rows) - 1)]

    @property
    def at_end(self) -> bool:
        return self.cursor >= len(self.rows) - 1

    def seek(self, index: int) -> None:
        """Move the cursor. Landing on the newest row resumes following."""
        if not self.rows:
            return
        self.cursor = max(0, min(index, len(self.rows) - 1))
        self.following = self.mode == LIVE and self.at_end
        self._cache = None

    def step(self, delta: int = 1) -> None:
        self.seek(self.cursor + delta)

    def follow(self) -> None:
        """Jump to the newest row and stay there."""
        self.cursor = max(len(self.rows) - 1, 0)
        self.following = True
        self._cache = None

    # --- views ------------------------------------------------------------
    @property
    def stale(self) -> bool:
        return (self.mode == LIVE and bool(self.last_rx)
                and (time.time() - self.last_rx) > 2.0)

    def fps(self) -> float:
        """Frames per second implied by the loop period around the cursor."""
        recent = [r["loop_us"] for r in self.upto()[-60:] if r.get("loop_us")]
        if not recent:
            return 0.0
        mean_us = sum(recent) / len(recent)
        return 1e6 / mean_us if mean_us else 0.0

    def upto(self) -> list[T.Row]:
        """Everything the session had seen by the cursor."""
        return self.rows[:self.cursor + 1]

    def window(self, seconds: int | None) -> list[T.Row]:
        """The last `seconds` of rows ending at the cursor.

        Rows carry no wall-clock timestamp, so the count is derived from the
        measured frame rate rather than filtered. Approximate by construction,
        which is why the panel using it names the window it is showing."""
        rows = self.upto()
        if seconds is None or not rows:
            return rows
        fps = self.fps() or 15.0
        return rows[-int(seconds * fps):] or rows

    def summary(self, seconds: int | None = None) -> T.Stats:
        """Cached `telemetry.summarise` over the chosen window."""
        key = (seconds, self.cursor, len(self.rows))
        if self._cache and self._cache[0] == key:
            return self._cache[1]
        stats = T.summarise(self.window(seconds))
        self._cache = (key, stats)
        return stats

    def series(self, field: str, n: int) -> list[int]:
        return [r.get(field, 0) for r in self.upto()[-n:]]

    def scores(self) -> list[int]:
        """The displayed frame's seven class scores, or zeros."""
        row = self.current
        if all(k in row for k in T.SCORE_KEYS):
            return [row[k] for k in T.SCORE_KEYS]
        return [0] * len(T.EMOTIONS)

    def elapsed(self, index: int | None = None) -> float:
        """Seconds from the start of the session to `index`, from loop times."""
        end = self.cursor if index is None else index
        return sum(r.get("loop_us", 0) for r in self.rows[:end + 1]) / 1e6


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
