"""Tests for capture provenance.

A measurement nobody can trace to a build is an anecdote. These pin the two
properties that make the trace worth anything: the block survives a round trip
through the file, and the parser that reads the rows ignores it completely.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pjw import provenance as P                                  # noqa: E402
from pjw import telemetry as T                                   # noqa: E402


def _rows(n: int = 5) -> str:
    row = dict(zip(T.COLUMNS, [0] * len(T.COLUMNS)))
    row.update(faces=1, loop_us=66500, ui_us=21620, emotion=3)
    line = ",".join(str(row[c]) for c in T.COLUMNS)
    return ",".join(T.COLUMNS) + "\n" + "\n".join([line] * n) + "\n"


def test_header_round_trips(tmp_path):
    meta = {"recorded": "2026-08-03T19:48:02", "commit": "a1b2c3d-dirty",
            "image": "9f8e7d6c", "label": "smiling, bright light"}
    f = tmp_path / "c.csv"
    f.write_text(P.header(meta) + _rows())
    assert P.read(f) == meta


def test_rows_are_unaffected_by_the_provenance_block(tmp_path):
    """The parser must ignore comments outright, not fail to parse them.

    Left to fail parsing they would still be counted when the column width is
    inferred for a headerless capture."""
    f = tmp_path / "c.csv"
    f.write_text(P.header({"commit": "abc1234"}) + _rows(7))
    assert len(T.load(f)) == 7


def test_headerless_capture_with_provenance_still_infers_columns(tmp_path):
    legacy = ",".join(str(i) for i in range(13))
    f = tmp_path / "old.csv"
    f.write_text(P.header({"image": "deadbeef"}) + "\n".join([legacy] * 6))
    rows = T.load(f)
    assert len(rows) == 6 and "s_happy" not in rows[0]


def test_read_returns_empty_for_a_capture_without_provenance(tmp_path):
    f = tmp_path / "bare.csv"
    f.write_text(_rows())
    assert P.read(f) == {}


def test_only_leading_comments_are_provenance(tmp_path):
    """A stray `#` mid-file is not metadata and must not be collected."""
    f = tmp_path / "c.csv"
    f.write_text(P.header({"commit": "abc1234"}) + _rows() + "# note: later\n")
    assert P.read(f) == {"commit": "abc1234"}


def test_marks_are_read_from_anywhere_in_the_file(tmp_path):
    """Markers sit mid-capture, unlike the provenance block which leads it."""
    f = tmp_path / "m.csv"
    f.write_text(P.header({"image": "abc12345"}) + _rows(3)
                 + "# mark: turned away @ 412\n" + _rows(3)
                 + "# mark: lights on @ 900\n")
    assert P.marks(f) == [(412, "turned away"), (900, "lights on")]
    assert P.read(f) == {"image": "abc12345"}, "a marker leaked into provenance"


def test_marks_tolerate_a_missing_frame_number(tmp_path):
    f = tmp_path / "m.csv"
    f.write_text("# mark: no frame here\n" + _rows(2))
    assert P.marks(f) == [(-1, "no frame here")]


def test_a_capture_with_markers_still_parses_cleanly(tmp_path):
    f = tmp_path / "m.csv"
    f.write_text(_rows(4) + "# mark: something @ 2\n"
                 + _rows(4).split("\n", 1)[1])       # rows only, no second header
    assert len(T.load(f)) == 8


def test_tag_prefers_the_image_over_the_commit():
    """The board runs what was flashed, not what was committed."""
    assert P.tag({"commit": "a1b2c3d", "image": "9f8e7d6c"}) == "9f8e7d6c"
    assert P.tag({"commit": "a1b2c3d"}) == "a1b2c3d"
    assert P.tag({"commit": "a1b2c3d-dirty"}) == "a1b2c3dd"
    assert P.tag({}) == ""


def _repo_root() -> Path:
    """Walk up to the .git directory rather than counting parents.

    This file used to be tools/tests/, and is now tests/ - a hardcoded depth
    silently pointed at the desktop after the split."""
    for parent in Path(__file__).resolve().parents:
        if (parent / ".git").exists():
            return parent
    return Path(__file__).resolve().parents[1]


def test_snapshot_names_this_repository():
    meta = P.snapshot(repo=_repo_root())
    assert "recorded" in meta
    assert len(meta.get("commit", "").split("-")[0]) == 7, meta


def test_snapshot_survives_a_directory_that_is_not_a_repo(tmp_path):
    meta = P.snapshot(repo=tmp_path)
    assert "recorded" in meta and "commit" not in meta
