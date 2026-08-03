"""Tests for the telemetry schema and statistics.

These exist because of two specific bugs that shipped and were quoted at a
reader before anyone noticed:

  - columns were matched by POSITION, so inserting ui_us ahead of loop_us made
    every tool silently report the render time as the loop time. A capture was
    described as "29 ms loops, 33 fps" when the board was doing 71 ms and 14.
  - the firmware header and the host's column tuple drifted to 20 vs 13 entries.

Both are one assertion each. Neither needs a board.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pjw import telemetry as T                                   # noqa: E402

def _perf_source() -> str:
    """The firmware file that prints the CSV header.

    Its location is configuration, not a fixed number of directories up: the
    firmware is a separate repository. These two tests check a contract that
    spans both, so where the firmware is absent they skip - the contract is
    unverifiable there, which is not the same as satisfied."""
    from pjw import config

    path = config.load().firmware / "MiniSlotMachine" / "Src" / "msm_perf.c"
    if not path.exists():
        pytest.skip(f"firmware not available ({path}) - set `firmware` in "
                    f"pjw.toml to check this contract")
    return path.read_text(errors="replace")


def _row(**over) -> str:
    base = dict(zip(T.COLUMNS, [0] * len(T.COLUMNS)))
    base.update(over)
    return ",".join(str(base[c]) for c in T.COLUMNS)


# --- the bug that started all this ----------------------------------------
def test_columns_match_the_firmware_header():
    """The host schema must equal the header the board actually prints."""
    src = _perf_source()
    start = src.index('printf("frame')
    header = "".join(
        part for part in
        __import__("re").findall(r'"([^"]*)"', src[start:src.index("header = 1")])
    ).replace("\\r\\n", "")
    assert tuple(header.split(",")) == T.COLUMNS, (
        "firmware header and telemetry.COLUMNS disagree - this is the drift "
        "that made the tools report ui_us as loop_us")


def test_format_string_has_one_spec_per_column():
    src = _perf_source()
    seg = src[src.index('printf("%lu'):]
    fmt = "".join(__import__("re").findall(r'"([^"]*)"', seg[:seg.index("(unsigned")]))
    assert fmt.count("%") == len(T.COLUMNS)


def test_named_lookup_survives_column_insertion():
    """A row is read by name, so an extra column cannot shift the others."""
    shifted = ("frame", "faces", "det_us", "crop_us", "emo_us",
               "NEW", "ui_us", "loop_us", "fps_x100")
    row = T.parse_line("1,2,3,4,5,999,6,7,800", shifted)
    assert row["ui_us"] == 6 and row["loop_us"] == 7


def test_parse_rejects_wrong_width():
    assert T.parse_line("1,2,3", T.COLUMNS) is None
    assert T.parse_line("not,a,number" + ",0" * (len(T.COLUMNS) - 3)) is None


# --- headerless captures --------------------------------------------------
# Recording starts mid-stream, so most real captures have no header at all.
# Requiring the current 20-column schema made every archived session read as
# "no usable rows" - the analysis silently had nothing to analyse.
LEGACY_ROW = ",".join(str(i) for i in range(13))
TRUNCATED = "1,2,3,4,5"


def test_load_infers_the_schema_of_a_headerless_legacy_capture(tmp_path):
    f = tmp_path / "old.csv"
    f.write_text("\n".join([LEGACY_ROW] * 4))
    rows = T.load(f)
    assert len(rows) == 4
    assert rows[0]["loop_us"] == 6 and "s_happy" not in rows[0]


def test_load_drops_truncated_lines_instead_of_zero_filling_them(tmp_path):
    """The real sessions carry six 5-field fragments among 357 good rows.

    A fragment is corruption, not an older format. Mapping one onto the leading
    columns would invent a frame that rendered in zero microseconds."""
    f = tmp_path / "mixed.csv"
    f.write_text("\n".join([LEGACY_ROW] * 10 + [TRUNCATED] * 3))
    assert len(T.load(f)) == 10


def test_inferred_width_is_the_mode_not_the_first_row(tmp_path):
    f = tmp_path / "lead.csv"
    f.write_text("\n".join([TRUNCATED] + [LEGACY_ROW] * 5))
    assert len(T.load(f)) == 5


def test_load_prefers_the_boards_own_header(tmp_path):
    """A capture that starts mid-stream falls back; one with a header trusts it."""
    f = tmp_path / "c.csv"
    f.write_text("frame,faces,loop_us\n1,1,66000\n")
    rows = T.load(f)
    assert rows == [{"frame": 1, "faces": 1, "loop_us": 66000}]


# --- statistics -----------------------------------------------------------
def test_celebrations_are_excluded_not_averaged():
    rows = [T.parse_line(_row(ui_us=22000, loop_us=66000)) for _ in range(10)]
    rows.append(T.parse_line(_row(ui_us=900000, loop_us=900000)))
    s = T.summarise(rows)
    assert s.celebrations == 1
    assert s.median_us["loop_us"] == pytest.approx(66.0)


def test_dwell_counts_runs_not_frames():
    seq = [3, 3, 3, 4, 3, 3]           # happy x3, sad x1, happy x2
    rows = [T.parse_line(_row(emotion=e)) for e in seq]
    runs = T.dwell(rows)
    assert sorted(runs[3]) == [2, 3]
    assert runs[4] == [1]


def test_dwell_ignores_gaps_with_no_face():
    rows = [T.parse_line(_row(emotion=e)) for e in (3, 3, -1, -1, 3)]
    assert sorted(T.dwell(rows)[3]) == [1, 2]


def test_events_find_spins_and_wins_from_the_counters():
    """A spin is where the cumulative counter goes up, not where it is high."""
    seq = [(0, 0), (0, 0), (1, 0), (1, 0), (2, 1), (2, 1), (3, 1)]
    rows = [T.parse_line(_row(spins=s, wins=w)) for s, w in seq]
    ev = T.events(rows)
    assert ev["spin"] == [2, 4, 6]
    assert ev["win"] == [4]


def test_a_counter_reset_is_not_an_event():
    """The board rebooting mid-capture must not read as hundreds of spins."""
    seq = [(40, 12), (41, 12), (0, 0), (1, 0)]
    rows = [T.parse_line(_row(spins=s, wins=w)) for s, w in seq]
    assert T.events(rows)["spin"] == [1, 3]


def test_events_are_empty_without_the_columns():
    legacy = T.COLUMNS[:8]
    rows = [T.parse_line(",".join(["0"] * 8), legacy) for _ in range(3)]
    assert T.events(rows) == {"spin": [], "win": []}


def test_spins_take_the_odds_from_the_spin_row_itself():
    """The firmware adjusts the chance AFTER resolving a spin.

    Checked against a real capture: chance 36 on the spin row, 37 on the next.
    Reading the following row would report every spin at the wrong odds."""
    seq = [(36, 0, 0), (36, 1, 0), (37, 1, 0), (35, 2, 1), (34, 2, 1)]
    rows = [T.parse_line(_row(chance=c, spins=s, wins=w, emotion=3))
            for c, s, w in seq]
    spins = T.spins(rows)
    assert [s.chance for s in spins] == [36, 35]
    assert [s.won for s in spins] == [False, True]
    assert all(s.emotion == 3 for s in spins)


def test_spins_are_empty_when_nobody_played():
    rows = [T.parse_line(_row(spins=0, wins=0)) for _ in range(5)]
    assert T.spins(rows) == []


def test_wilson_is_honest_about_small_samples():
    """2 wins in 19 is not evidence of a 10.5% rate."""
    lo, hi = T.wilson(2, 19)
    assert lo < 5 and hi > 25, (lo, hi)
    assert 0.0 <= lo <= hi <= 100.0
    assert T.wilson(0, 0) == (0.0, 0.0)


def test_wilson_narrows_as_the_sample_grows():
    narrow = T.wilson(200, 1900)
    wide = T.wilson(2, 19)
    assert (narrow[1] - narrow[0]) < (wide[1] - wide[0]) / 3


def test_runner_up_pairs_counts_who_came_second():
    """Not a confusion matrix - there is no ground truth on the board.

    What it shows is which classes the model cannot separate, which is a
    statement about the model rather than about any one frame."""
    a = dict(zip(T.SCORE_KEYS, (5, 5, 5, 60, 20, 3, 2)))     # happy over sad
    b = dict(zip(T.SCORE_KEYS, (5, 5, 5, 55, 30, 3, 2)))     # happy over sad
    c = dict(zip(T.SCORE_KEYS, (5, 5, 5, 20, 60, 3, 2)))     # sad over happy
    rows = [T.parse_line(_row(**s)) for s in (a, b, c)]
    assert T.runner_up_pairs(rows) == {(3, 4): 2, (4, 3): 1}


def test_runner_up_pairs_skips_captures_without_scores():
    legacy = T.COLUMNS[:13]
    rows = [T.parse_line(",".join(["0"] * 13), legacy)]
    assert T.runner_up_pairs(rows) == {}


def test_margin_is_winner_minus_runner_up():
    scores = dict(zip(T.SCORE_KEYS, (5, 5, 5, 60, 20, 3, 2)))
    row = T.parse_line(_row(emotion=3, **scores))
    assert T.margins([row]) == [40]


def test_tie_fraction_flags_near_ties():
    tie = dict(zip(T.SCORE_KEYS, (0, 0, 0, 31, 29, 0, 0)))
    clear = dict(zip(T.SCORE_KEYS, (0, 0, 0, 80, 5, 0, 0)))
    rows = [T.parse_line(_row(emotion=3, **tie)),
            T.parse_line(_row(emotion=3, **clear))]
    assert T.summarise(rows).tie_fraction == pytest.approx(50.0)


def test_summarise_handles_a_capture_with_no_faces():
    rows = [T.parse_line(_row(emotion=-1, loop_us=66000)) for _ in range(5)]
    s = T.summarise(rows)
    assert s.share == {} and s.margins == [] and s.fps == pytest.approx(1000 / 66)


def test_summarise_tolerates_legacy_13_column_captures():
    """Firmware predating the score columns must still analyse."""
    legacy = T.COLUMNS[:13]
    rows = [T.parse_line(",".join(["0"] * 13), legacy) for _ in range(3)]
    s = T.summarise(rows)
    assert s.margins == []          # no score columns, so no margin to report
