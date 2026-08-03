"""Tests for the live monitor, driven by synthetic rows instead of a board.

This is the largest module in the package and was the only one with no
coverage, because it is a GUI that talks to a serial port. Neither is actually
required: the window can be built, fed rows and torn down without ever entering
the event loop, and the serial reader is skipped entirely when no port is given.

What this pins down is the wiring, which is what the refactor put at risk - the
monitor keeps its own running histograms and dwell counters rather than calling
telemetry.summarise, so it is the one place where a schema change can go
unnoticed. Feeding it the header the board really prints exercises exactly that
path.
"""
from __future__ import annotations

import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pjw import telemetry as T                                   # noqa: E402

tk = pytest.importorskip("tkinter")


@pytest.fixture
def app(tmp_path, monkeypatch):
    """A live Monitor with no serial port, writing into a temporary directory."""
    from pjw import monitor

    try:
        root = tk.Tk()
    except tk.TclError:                       # no display - headless CI
        pytest.skip("no display available")
    root.destroy()

    # the label prompt is modal, and DATA_DIR is the repository's docs/data
    monkeypatch.setattr(monitor.simpledialog, "askstring",
                        lambda *a, **k: "unit test")
    monkeypatch.setattr(monitor, "DATA_DIR", tmp_path)

    win = monitor.Monitor(None, 921600)
    win.update_idletasks()
    yield win
    win.destroy()


def _row(**over) -> str:
    base = dict(zip(T.COLUMNS, [0] * len(T.COLUMNS)))
    base.update(over)
    return ",".join(str(base[c]) for c in T.COLUMNS)


def _feed(app, n: int, first: int = 0) -> None:
    rng = random.Random(0)
    for i in range(first, first + n):
        e = rng.choice([3, 4, 6])
        scores = {k: rng.randint(0, 20) for k in T.SCORE_KEYS}
        scores[T.SCORE_KEYS[e]] = rng.randint(40, 90)
        app._on_line(_row(frame=i, faces=1, det_us=3000, crop_us=900,
                          emo_us=2200, ui_us=22000, loop_us=66000,
                          fps_x100=1515, emotion=e, conf=70, chance=33,
                          spins=i // 5, wins=i // 15, **scores))


def test_ingests_the_header_the_firmware_prints(app):
    """The board's own header must configure the monitor's columns."""
    app._on_line(",".join(T.COLUMNS))
    assert app.cols == list(T.COLUMNS) or tuple(app.cols) == T.COLUMNS


def test_rows_reach_the_histograms_and_panels(app):
    app._on_line(",".join(T.COLUMNS))
    _feed(app, 60)
    app._refresh()
    assert len(app.hist_loop) == 60
    assert len(app.scores) == len(T.EMOTIONS)
    assert app.dwell, "no dwell runs recorded - emotion column not being read"


def test_experiment_writes_a_capture_that_reloads(app, tmp_path):
    """Stop must leave a file the offline analysis can read back.

    The recorder writes its own header, so an experiment is self-describing
    even though the connection joined mid-stream and never saw the board's."""
    app._on_line(",".join(T.COLUMNS))
    app._toggle_record()
    _feed(app, 25, first=100)
    app._toggle_record()

    written = sorted(p.suffix for p in tmp_path.iterdir())
    assert written == [".csv", ".md", ".png"], "report artefacts missing"

    csv = next(p for p in tmp_path.iterdir() if p.suffix == ".csv")
    assert len(T.load(csv)) == 25 == app.rec_rows


def test_recording_survives_a_truncated_line(app, tmp_path):
    """A serial fragment must not stop the recording or corrupt the file."""
    app._on_line(",".join(T.COLUMNS))
    app._toggle_record()
    _feed(app, 5)
    app._on_line("1,2,3")                     # a truncated row, as really occurs
    _feed(app, 5, first=50)
    app._toggle_record()

    csv = next(p for p in tmp_path.iterdir() if p.suffix == ".csv")
    assert len(T.load(csv)) == 10
