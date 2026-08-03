"""Tests for replay, which needs neither a board nor a display.

ReplaySource pushes onto the same queue as the serial reader, so these also
pin the property that makes replay worth having: what the window receives from
a file is indistinguishable from what it receives from the board.
"""
from __future__ import annotations

import queue
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pjw import telemetry as T                                   # noqa: E402
from pjw.monitor import sources                                  # noqa: E402


def _capture(path: Path, n: int = 30, header: bool = True) -> Path:
    lines = [",".join(T.COLUMNS)] if header else []
    for i in range(n):
        row = dict(zip(T.COLUMNS, [0] * len(T.COLUMNS)))
        row.update(frame=i, faces=1, loop_us=66500, ui_us=21620, emotion=3)
        lines.append(",".join(str(row[c]) for c in T.COLUMNS))
    path.write_text("\n".join(lines))
    return path


def _drain(q: queue.Queue, want: int, timeout: float = 5.0) -> list[str]:
    lines: list[str] = []
    end = time.time() + timeout
    while len(lines) < want and time.time() < end:
        try:
            kind, payload = q.get(timeout=0.1)
        except queue.Empty:
            continue
        if kind == "line":
            lines.append(payload)
    return lines


def test_replays_every_row_in_order(tmp_path):
    src = sources.ReplaySource(_capture(tmp_path / "c.csv", 30))
    src.speed = 0                                    # unthrottled
    q: queue.Queue = queue.Queue()
    src.start(q)
    try:
        lines = _drain(q, 31)                        # header + 30 rows
    finally:
        src.stop()
    assert lines[0].startswith("frame"), "the header must be replayed too"
    frames = [T.parse_line(ln)["frame"] for ln in lines[1:31]]
    assert frames == list(range(30))


def test_emits_the_header_so_replay_is_self_describing(tmp_path):
    src = sources.ReplaySource(_capture(tmp_path / "h.csv", 3))
    assert src.header is not None
    assert src.total == 3, "the header must not be counted as a data row"


def test_a_headerless_capture_still_replays(tmp_path):
    """Most real captures start mid-stream and have no header."""
    src = sources.ReplaySource(_capture(tmp_path / "n.csv", 5, header=False))
    assert src.header is None and src.total == 5


def test_pause_stops_the_stream_and_play_resumes_it(tmp_path):
    # Throttled deliberately: unthrottled, 200 rows drain before the pause can
    # land, and the test would be measuring the end of the file instead.
    src = sources.ReplaySource(_capture(tmp_path / "p.csv", 200))
    src.speed = 16
    q: queue.Queue = queue.Queue()
    src.start(q)
    try:
        _drain(q, 5)
        src.pause()
        time.sleep(0.25)
        while not q.empty():                         # clear what was in flight
            q.get()
        time.sleep(0.25)
        assert q.empty(), "still emitting while paused"
        src.play()
        assert _drain(q, 3, timeout=3.0), "did not resume"
    finally:
        src.stop()


def test_play_at_the_end_rewinds(tmp_path):
    """Reaching the end is how a replay normally finishes; play must work."""
    src = sources.ReplaySource(_capture(tmp_path / "e.csv", 10))
    src.seek(src.total)
    src.play()
    assert src.pos == 0


def test_seek_moves_the_position(tmp_path):
    src = sources.ReplaySource(_capture(tmp_path / "s.csv", 100))
    src.seek(60)
    assert src.pos == 60
    src.seek(10_000)
    assert src.pos == src.total, "seek must clamp to the end"
    src.seek(-5)
    assert src.pos == 0


def test_step_emits_exactly_one_row_and_pauses(tmp_path):
    src = sources.ReplaySource(_capture(tmp_path / "t.csv", 20))
    q: queue.Queue = queue.Queue()
    src.start(q)
    src.pause()
    time.sleep(0.2)
    while not q.empty():
        q.get()
    try:
        src.step()
        assert len(_drain(q, 1, timeout=1.0)) == 1
        assert not src.playing
    finally:
        src.stop()


def test_celebration_rows_do_not_freeze_playback(tmp_path):
    """A 900 ms win frame must not stall replay for most of a second."""
    src = sources.ReplaySource(_capture(tmp_path / "w.csv", 2))
    huge = ",".join(["0", "1", "0", "0", "0", "900000", "900000"] +
                    ["0"] * (len(T.COLUMNS) - 7))
    assert src._period(huge) <= 0.25


def test_period_follows_the_recorded_loop_time(tmp_path):
    src = sources.ReplaySource(_capture(tmp_path / "r.csv", 2))
    line = ",".join(["0", "1", "0", "0", "0", "21620", "66500"] +
                    ["0"] * (len(T.COLUMNS) - 7))
    assert src._period(line) == pytest.approx(0.0665)
