"""Tests for the cursor, which is the whole design of the monitor.

Every panel asks the state for "now" and for the window leading up to it, and
none of them know that "now" is a movable index. These pin that: seeking must
change what the panels would draw, and following must mean the cursor is
dragged along by arriving rows without anyone having to say so.

No board and no display needed.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pjw import provenance as P                                  # noqa: E402
from pjw import telemetry as T                                   # noqa: E402
from pjw.monitor.state import FILE, LIVE, State                  # noqa: E402


def _line(**over) -> str:
    row = dict(zip(T.COLUMNS, [0] * len(T.COLUMNS)))
    row.update(loop_us=66_500, ui_us=21_620, faces=1)
    row.update(over)
    return ",".join(str(row[c]) for c in T.COLUMNS)


def _fed(n: int = 20, **over) -> State:
    st = State()
    st.mode = LIVE
    st.add_line(",".join(T.COLUMNS))
    for i in range(n):
        st.add_line(_line(frame=i, emotion=i % 7, **over))
    return st


def _capture(path: Path, n: int = 30, meta: dict | None = None) -> Path:
    body = "\n".join(_line(frame=i, emotion=3) for i in range(n))
    path.write_text((P.header(meta) if meta else "")
                    + ",".join(T.COLUMNS) + "\n" + body + "\n")
    return path


# --- following ------------------------------------------------------------
def test_new_rows_drag_the_cursor_while_following():
    st = _fed(20)
    assert st.following and st.cursor == 19
    assert st.current["frame"] == 19


def test_scrubbing_back_stops_following_and_freezes_the_view():
    st = _fed(20)
    st.seek(5)
    assert not st.following
    assert st.current["frame"] == 5
    st.add_line(_line(frame=99))
    assert st.current["frame"] == 5, "arriving rows moved a parked cursor"
    assert st.total == 21, "but they must still be collected"


def test_follow_catches_back_up():
    st = _fed(20)
    st.seek(3)
    st.follow()
    assert st.following and st.current["frame"] == 19


def test_seeking_to_the_newest_row_resumes_following_when_live():
    st = _fed(20)
    st.seek(0)
    st.seek(st.total - 1)
    assert st.following


def test_seek_clamps():
    st = _fed(10)
    st.seek(-5)
    assert st.cursor == 0
    st.seek(10_000)
    assert st.cursor == 9


def test_step_moves_one_frame():
    st = _fed(10)
    st.seek(4)
    st.step(1)
    assert st.current["frame"] == 5
    st.step(-2)
    assert st.current["frame"] == 3


# --- what the panels see --------------------------------------------------
def test_windows_end_at_the_cursor_not_at_the_newest_row():
    """This is what makes scrubbing work without a second rendering path."""
    st = _fed(100)
    st.seek(49)
    assert st.upto()[-1]["frame"] == 49
    assert st.summary(None).frames == 50
    assert st.series("loop_us", 10)[-1] == st.rows[49]["loop_us"]


def test_scores_come_from_the_displayed_frame():
    st = State()
    st.mode = LIVE
    st.add_line(",".join(T.COLUMNS))
    st.add_line(_line(frame=0, **dict(zip(T.SCORE_KEYS, [90, 0, 0, 0, 0, 0, 0]))))
    st.add_line(_line(frame=1, **dict(zip(T.SCORE_KEYS, [0, 0, 0, 80, 0, 0, 0]))))
    assert st.scores()[3] == 80
    st.seek(0)
    assert st.scores()[0] == 90


def test_summary_is_recomputed_when_the_cursor_moves():
    """The cache key has to include the cursor, or scrubbing shows stale stats."""
    st = _fed(60)
    whole = st.summary(None).frames
    st.seek(9)
    assert st.summary(None).frames == 10 != whole


# --- loading --------------------------------------------------------------
def test_load_file_replaces_everything_and_shows_the_whole_capture(tmp_path):
    """Parked at the end, so the analysis panels are populated on open.

    Opening at row 0 left every window ending at row 0: a capture with 19
    spins in it reported "no spins yet" until you scrubbed to the far side."""
    st = _fed(20)
    st.load_file(_capture(tmp_path / "c.csv", 30))
    assert st.mode == FILE
    assert st.total == 30 and st.cursor == 29
    assert len(st.upto()) == 30, "the panels would see an empty capture"
    assert not st.following, "a loaded file must not chase a live stream"


def test_load_file_reads_provenance(tmp_path):
    st = State()
    st.load_file(_capture(tmp_path / "c.csv", 5,
                          meta={"image": "a5bd1bc9", "label": "smiling"}))
    assert st.meta["image"] == "a5bd1bc9"
    assert st.source_name.endswith(".csv")


def test_load_file_rejects_a_file_with_no_rows(tmp_path):
    empty = tmp_path / "empty.csv"
    empty.write_text(",".join(T.COLUMNS) + "\n")
    with pytest.raises(ValueError):
        State().load_file(empty)


def test_markers_are_resolved_from_frame_numbers_to_row_positions(tmp_path):
    """A marker records the board's frame counter, which does not start at 0.

    The firmware had already rendered 214,773 frames when one capture began,
    so using the recorded number as an index would land nowhere."""
    f = tmp_path / "m.csv"
    body = "\n".join(_line(frame=200_000 + i) for i in range(10))
    f.write_text(",".join(T.COLUMNS) + "\n" + body + "\n"
                 + "# mark: turned away @ 200004\n")
    st = State()
    st.load_file(f)
    assert st.marks == [(200_004, "turned away")]
    assert st.mark_indices() == [4]
    assert st.mark_near(4) == "turned away"
    assert st.mark_near(9) == ""


def test_a_marker_for_a_frame_that_is_not_in_the_file_is_dropped(tmp_path):
    f = tmp_path / "m.csv"
    f.write_text(",".join(T.COLUMNS) + "\n"
                 + "\n".join(_line(frame=i) for i in range(5)) + "\n"
                 + "# mark: nowhere @ 99999\n")
    st = State()
    st.load_file(f)
    assert st.mark_indices() == []


def test_markers_cut_a_capture_into_segments(tmp_path):
    """Two segments of one recording cannot differ by firmware.

    That makes a within-session comparison worth more than two files."""
    f = tmp_path / "seg.csv"
    f.write_text(",".join(T.COLUMNS) + "\n"
                 + "\n".join(_line(frame=i) for i in range(30)) + "\n"
                 + "# mark: lights on @ 10\n# mark: lights off @ 20\n")
    st = State()
    st.load_file(f)
    assert st.segments() == [(0, 10, "start"), (10, 20, "lights on"),
                             (20, 30, "lights off")]
    assert st.segment_at(15) == (10, 20, "lights on")
    assert st.segment_at(29) == (20, 30, "lights off")


def test_a_capture_without_markers_has_no_segments(tmp_path):
    st = State()
    st.load_file(_capture(tmp_path / "plain.csv", 10))
    assert st.segments() == [] and st.segment_at(3) is None


def test_a_loaded_file_is_not_stale(tmp_path):
    """Staleness means the board stopped talking; a file never was talking."""
    st = State()
    st.load_file(_capture(tmp_path / "c.csv", 5))
    assert not st.stale


# --- housekeeping ---------------------------------------------------------
def test_the_buffer_is_bounded_and_the_cursor_survives_trimming(monkeypatch):
    from pjw.monitor import state as S

    monkeypatch.setattr(S, "MAXROWS", 50)
    st = State()
    st.mode = LIVE
    st.add_line(",".join(T.COLUMNS))
    for i in range(120):
        st.add_line(_line(frame=i))
    assert st.total == 50
    assert st.current["frame"] == 119, "following lost the newest row"


def test_elapsed_is_derived_from_loop_times():
    st = _fed(10)                                # 66.5 ms each
    assert st.elapsed(9) == pytest.approx(0.665, abs=1e-3)
