"""Tests for the monitor: layout, ingestion, recording.

Driven by synthetic rows instead of a board. The window can be built, fed and
torn down without ever entering the event loop, and no source is started when
`autostart=False`, so none of this needs hardware.

The layout tests are the reason this file exists. The footer being allocated
one pixel while the emotion table was clipped to a quarter of its height was
mechanically detectable and shipped anyway - the same category as the
position-indexed columns and the dropped `$(SIGNER)` clause.
"""
from __future__ import annotations

import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pjw import telemetry as T                                   # noqa: E402

tk = pytest.importorskip("tkinter")


@pytest.fixture(scope="session")
def window():
    """One Tk interpreter for the whole session.

    Not for speed. Creating and destroying a root per test made this suite
    fail roughly one run in three with Tcl unable to read its own library -
    "couldn't read file ... init.tcl: No error" - which is a flaw in this
    Python's Tcl installation, not in the window. Ten interpreters became one,
    and the flakiness went with it.

    The cost is shared state between tests, so `app` resets it explicitly."""
    from pjw.monitor import app as A

    try:
        win = A.Monitor(None, 115200, autostart=False)
    except tk.TclError as e:                             # headless CI
        pytest.skip(f"no usable Tk: {e}")
    win.update_idletasks()
    yield win
    win.destroy()


@pytest.fixture
def app(window, tmp_path, monkeypatch):
    """The window, reset, writing into a temporary data directory."""
    from pjw.monitor import app as A

    monkeypatch.setattr(A, "DATA_DIR", tmp_path)
    monkeypatch.setattr(A.simpledialog, "askstring", lambda *a, **k: "unit test")
    monkeypatch.setattr(window.library, "data_dir", tmp_path)

    window.state.reset()
    window.recording = False
    window.rec_file = None
    window.rec_rows = 0
    return window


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
        app._on_line(_row(frame=i, faces=1, det_us=4000, crop_us=970,
                          emo_us=2420, ui_us=21620, loop_us=66500,
                          fps_x100=1504, emotion=e, conf=70, chance=41,
                          spins=i // 5, wins=i // 15, **scores))


# --- the bug that started this -------------------------------------------
def test_footer_gets_its_full_height_at_the_default_size(app):
    """The capture button must be on screen.

    It was allocated 1 px at y=0 because the expanding table was packed first,
    so pack handed it everything that was left and the bar got nothing."""
    app.geometry("1060x760")
    app.update_idletasks()
    app.update()
    assert app.footer.winfo_height() >= app.footer.winfo_reqheight(), (
        "footer is being crushed - is it still packed BEFORE the notebook?")


def test_footer_survives_the_minimum_window_size(app):
    """Shrinking must eat into the charts, never into the controls."""
    w, h = app.minsize()
    app.geometry(f"{w}x{h}")
    app.update_idletasks()
    app.update()
    assert app.footer.winfo_height() >= app.footer.winfo_reqheight()
    assert app.btn_rec.winfo_viewable(), "the record button is off screen"


def test_record_button_is_inside_the_window(app):
    app.geometry("1060x760")
    app.update_idletasks()
    app.update()
    bottom = app.footer.winfo_y() + app.footer.winfo_height()
    assert bottom <= app.winfo_height(), "footer hangs past the bottom edge"


# --- ingestion ------------------------------------------------------------
def test_board_header_configures_the_columns(app):
    app._on_line(",".join(T.COLUMNS))
    assert app.state.cols == T.COLUMNS


def test_rows_reach_the_state_and_every_panel_draws(app):
    app._on_line(",".join(T.COLUMNS))
    _feed(app, 80)
    assert len(app.state.rows) == 80
    for panel in (app.live, app.emotion, app.timing):
        panel.refresh(app.state)                 # must not raise
    app.update_idletasks()


def test_panels_draw_with_no_data_at_all(app):
    """Empty states, not tracebacks, before the first row arrives."""
    for panel in (app.live, app.emotion, app.timing, app.compare):
        panel.refresh(app.state)
    app.update_idletasks()


def test_statistics_match_telemetry_exactly(app):
    """The live numbers and the offline report must agree by construction.

    The old monitor kept its own dwell and share counters, computed over
    different windows from each other."""
    app._on_line(",".join(T.COLUMNS))
    _feed(app, 60)
    assert app.state.summary(None).share == T.summarise(app.state.rows).share


# --- recording ------------------------------------------------------------
def test_experiment_writes_a_capture_that_reloads(app, tmp_path):
    app._on_line(",".join(T.COLUMNS))
    _feed(app, 3)                                # telemetry must be arriving
    app.toggle_record()
    _feed(app, 25, first=100)
    app.toggle_record()

    assert sorted(p.suffix for p in tmp_path.iterdir()) == [".csv", ".md", ".png"]
    csv = next(p for p in tmp_path.iterdir() if p.suffix == ".csv")
    assert len(T.load(csv)) == 25 == app.rec_rows


def test_recording_refuses_when_nothing_is_arriving(app, tmp_path):
    """An empty capture is never what anyone wanted.

    This really happened: the window was opened in replay, playback finished,
    Record was pressed, and it wrote a 148-byte file containing the header and
    nothing else - then failed at the analysis step with a message that
    explained none of it."""
    app.toggle_record()
    assert not app.recording
    assert list(tmp_path.iterdir()) == [], "wrote a file with no data in it"
    assert "no telemetry" in app.lbl_rec.cget("text")


def test_recording_refuses_during_replay(app, tmp_path):
    """Recording a replay would just copy a file that already exists."""
    capture = tmp_path / "src.csv"
    capture.write_text(",".join(T.COLUMNS) + "\n" + _row(frame=1, loop_us=66500))
    app.start_replay(capture)
    try:
        app.toggle_record()
        assert not app.recording
        assert "Live" in app.lbl_rec.cget("text")
    finally:
        app.start_replay(None)


def test_an_empty_recording_is_removed_not_left_behind(app, tmp_path):
    """A header-only file must not show up in the library as a capture."""
    app._on_line(",".join(T.COLUMNS))
    _feed(app, 3)
    app.toggle_record()                          # allowed: rows are arriving
    assert app.recording
    app._stop_record()                           # but none arrived while on
    assert list(tmp_path.iterdir()) == []
    assert "nothing recorded" in app.lbl_rec.cget("text")


def test_live_button_returns_from_replay(app, tmp_path):
    capture = tmp_path / "r.csv"
    capture.write_text(",".join(T.COLUMNS) + "\n" + _row(frame=1, loop_us=66500))
    app.start_replay(capture)
    assert app.replaying
    app.go_live()
    assert not app.replaying


def test_recording_survives_a_truncated_line(app, tmp_path):
    """A serial fragment must not stop the recording or corrupt the file."""
    app._on_line(",".join(T.COLUMNS))
    _feed(app, 3)                                # telemetry must be arriving
    app.toggle_record()
    _feed(app, 5)
    app._on_line("1,2,3")                        # a fragment, as really occurs
    _feed(app, 5, first=50)
    app.toggle_record()

    csv = next(p for p in tmp_path.iterdir() if p.suffix == ".csv")
    assert len(T.load(csv)) == 10
