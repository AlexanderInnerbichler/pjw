"""Writing an experiment to disk.

Separated from the window because it owns a file handle and a set of rules
about what is worth recording, and neither is a display concern.

The rules exist because each was broken once. A capture with no rows in it was
written, and then failed at the analysis step with a message that explained
none of it. A capture ran for sixty seconds at 19% face coverage and nobody
noticed until it was over. Both are now refused or flagged while there is still
time to do something about them.

The raw CSV is never rewritten afterwards: a number in a report has to be
reproducible from the file sitting next to it.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .. import provenance

#: Recordings below this face coverage are flagged. Emotion figures from a run
#: the camera barely saw a face in describe nothing.
MIN_COVERAGE = 50.0


@dataclass
class Result:
    path: Path | None
    rows: int
    seconds: float
    coverage: float
    kept: bool
    message: str


class Recorder:
    """One experiment: open, stream, mark, close."""

    def __init__(self, data_dir: Path):
        self.data_dir = data_dir
        self.file = None
        self.path: Path | None = None
        self.rows = 0
        self.faces = 0
        self.label = ""
        self.t0 = 0.0

    @property
    def active(self) -> bool:
        return self.file is not None

    @property
    def seconds(self) -> float:
        return time.monotonic() - self.t0 if self.t0 else 0.0

    @property
    def coverage(self) -> float:
        return 100.0 * self.faces / max(self.rows, 1)

    # ----------------------------------------------------------------------
    def start(self, label: str, columns: tuple[str, ...], meta: dict) -> Path:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        slug = "".join(c if c.isalnum() else "_" for c in label.lower())[:32]
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        build = provenance.tag(meta)
        self.path = self.data_dir / (
            f"exp_{slug}_{stamp}" + (f"_{build}" if build else "") + ".csv")
        self.file = self.path.open("w", newline="", encoding="utf-8")
        # Provenance first, then the header. A capture has to say which build
        # produced it; six months on, a number nobody can trace to a firmware
        # image is an anecdote.
        self.file.write(provenance.header({**meta, "label": label}))
        # Self-describing offline: a connection made mid-stream never sees the
        # board's own header line.
        self.file.write(",".join(columns) + "\n")
        self.rows = self.faces = 0
        self.label = label
        self.t0 = time.monotonic()
        return self.path

    def write(self, line: str, row: dict) -> None:
        if not self.file:
            return
        self.file.write(line + "\n")
        self.rows += 1
        self.faces += bool(row.get("faces", 0))

    def mark(self, note: str, frame: int) -> None:
        """Stamp an event, as a comment so the rows stay untouched."""
        if self.file:
            self.file.write(f"# mark: {note} @ {frame}\n")

    def stop(self) -> Result:
        secs, rows, coverage = self.seconds, self.rows, self.coverage
        if self.file:
            self.file.close()
            self.file = None
        path, self.path = self.path, None
        self.t0 = 0.0

        if not rows:
            # A header and nothing else. Leaving it on disk means it turns up
            # in the library as a capture, which it is not.
            if path:
                path.unlink(missing_ok=True)
            return Result(None, 0, secs, 0.0, False,
                          f"nothing recorded in {secs:.0f}s - "
                          f"no telemetry arriving")

        note = "" if coverage >= MIN_COVERAGE else f"  ONLY {coverage:.0f}% face"
        return Result(path, rows, secs, coverage, True,
                      f"{rows} rows, {secs:.0f}s -> {path.name}{note}")
