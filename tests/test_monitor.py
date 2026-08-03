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
from pjw.monitor import state as S                               # noqa: E402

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

    # The window resolves its data directory from config at construction, so
    # the instance attribute is what matters - the module constant is only a
    # fallback for a checkout with no pjw.toml.
    monkeypatch.setattr(A, "DATA_DIR", tmp_path)
    monkeypatch.setattr(window, "data_dir", tmp_path)
    monkeypatch.setattr(A.simpledialog, "askstring", lambda *a, **k: "unit test")
    monkeypatch.setattr(window.library, "data_dir", tmp_path)

    window.state.reset()
    # Recording is only allowed while live, so tests start there. Nothing is
    # actually connected: autostart=False means no source was ever started.
    window.state.mode = S.LIVE
    window.rec.stop() if window.rec.active else None
    window.rec.data_dir = tmp_path
    window.rec.rows = window.rec.faces = 0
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

    # Markdown but NO figure: drawing one cost a matplotlib import and several
    # seconds on every stop, whether or not anyone wanted a picture.
    assert sorted(p.suffix for p in tmp_path.iterdir()) == [".csv", ".md"]
    csv = next(p for p in tmp_path.iterdir() if p.suffix == ".csv")
    assert len(T.load(csv)) == 25 == app.rec.rows


def test_recording_refuses_when_nothing_is_arriving(app, tmp_path):
    """An empty capture is never what anyone wanted.

    This really happened: the window was opened in replay, playback finished,
    Record was pressed, and it wrote a 148-byte file containing the header and
    nothing else - then failed at the analysis step with a message that
    explained none of it."""
    app.toggle_record()
    assert not app.rec.active
    assert list(tmp_path.iterdir()) == [], "wrote a file with no data in it"
    assert "no telemetry" in app.lbl_rec.cget("text")


def test_recording_refuses_unless_live(app, tmp_path):
    """Recording a loaded file would just copy a file that already exists."""
    capture = tmp_path / "src.csv"
    capture.write_text(",".join(T.COLUMNS) + "\n" + _row(frame=1, loop_us=66500))
    app.load_file(capture)
    assert app.state.mode == S.FILE
    app.toggle_record()
    assert not app.rec.active
    assert "Go Live" in app.lbl_rec.cget("text")


def test_an_empty_recording_is_removed_not_left_behind(app, tmp_path):
    """A header-only file must not show up in the library as a capture."""
    app._on_line(",".join(T.COLUMNS))
    _feed(app, 3)
    app.toggle_record()                          # allowed: rows are arriving
    assert app.rec.active
    app._stop_record()                           # but none arrived while on
    assert list(tmp_path.iterdir()) == []
    assert "nothing recorded" in app.lbl_rec.cget("text")


def test_offline_releases_the_port_and_keeps_the_rows(app):
    """Going offline is what lets `pjw capture` run while this is open."""
    app._on_line(",".join(T.COLUMNS))
    _feed(app, 10)
    app.go_offline()
    assert app.state.mode == S.OFFLINE
    assert app.source is None, "the serial source is still holding the port"
    assert app.state.total == 10, "rows were thrown away"
    # The badge said LIVE with nothing connected, because _use repainted the
    # header before the mode had been changed.
    assert "OFFLINE" in app.header.lbl_source.cget("text")


def test_the_badge_names_the_mode_in_every_state(app, tmp_path):
    app.go_offline()
    assert "OFFLINE" in app.header.lbl_source.cget("text")

    capture = tmp_path / "f.csv"
    capture.write_text(",".join(T.COLUMNS) + "\n"
                       + "\n".join(_row(frame=i, loop_us=66500) for i in range(3)))
    app.load_file(capture)
    assert "FILE" in app.header.lbl_source.cget("text")


def test_loading_a_file_leaves_live_mode(app, tmp_path):
    capture = tmp_path / "r.csv"
    capture.write_text(",".join(T.COLUMNS) + "\n"
                       + "\n".join(_row(frame=i, loop_us=66500) for i in range(4)))
    app.load_file(capture)
    assert app.state.mode == S.FILE and app.state.total == 4
    assert app.source is None, "loading a file must release the port"


def test_loading_a_file_discards_rows_still_queued_from_the_board(app, tmp_path):
    """Leftover live rows must not be appended to a loaded capture.

    Observed for real: loading a 265-row capture after a live session gave
    267 rows, the extra two being board frames still sitting in the queue."""
    capture = tmp_path / "f.csv"
    capture.write_text(",".join(T.COLUMNS) + "\n"
                       + "\n".join(_row(frame=i, loop_us=66500) for i in range(6)))
    app.q.put(("line", _row(frame=9001, loop_us=66500)))
    app.q.put(("line", _row(frame=9002, loop_us=66500)))

    app.load_file(capture)
    app._pump()                                      # would drain the leftovers
    assert app.state.total == 6, "board rows leaked into a loaded file"
    assert all(r["frame"] < 9000 for r in app.state.rows)


def test_a_bad_file_reports_instead_of_raising(app, tmp_path):
    junk = tmp_path / "junk.csv"
    junk.write_text("this is not telemetry\n")
    app.load_file(junk)                              # must not raise
    assert "cannot load" in app.lbl_rec.cget("text")


def test_markers_land_in_the_capture_without_disturbing_the_rows(app, tmp_path):
    """A marker is a comment, so the rows stay exactly what the board sent."""
    from pjw import provenance

    app._on_line(",".join(T.COLUMNS))
    _feed(app, 3)
    app.toggle_record()
    _feed(app, 5)
    app.add_marker()                                 # dialog stubbed to "unit test"
    _feed(app, 5, first=50)
    app.toggle_record()

    csv = next(p for p in tmp_path.iterdir() if p.suffix == ".csv")
    assert len(T.load(csv)) == 10, "the marker was parsed as a row"
    marks = provenance.marks(csv)
    assert len(marks) == 1 and marks[0][1] == "unit test"
    assert marks[0][0] >= 0, "the marker did not record a frame number"


def test_markers_are_refused_when_not_recording(app):
    app.add_marker()
    assert "need a recording" in app.lbl_rec.cget("text")


def test_compare_warns_when_the_builds_differ(app, tmp_path):
    """Two captures from different firmware are not comparable.

    Reported as a result once already: a 15 ms delta that mixed a real effect
    with a change in what was being measured."""
    from pjw import provenance

    def capture(name, image):
        p = tmp_path / name
        p.write_text(provenance.header({"image": image})
                     + ",".join(T.COLUMNS) + "\n"
                     + "\n".join(_row(frame=i, faces=1, loop_us=66500)
                                 for i in range(20)))
        return p

    app.compare.load("A", capture("a.csv", "aaaa1111"))
    app.compare.load("B", capture("b.csv", "aaaa1111"))
    assert "same firmware" in app.compare.banner.cget("text")

    app.compare.load("B", capture("c.csv", "bbbb2222"))
    assert "DIFFERENT FIRMWARE" in app.compare.banner.cget("text")


def test_compare_flags_captures_with_no_provenance(app, tmp_path):
    p = tmp_path / "old.csv"
    p.write_text(",".join(T.COLUMNS) + "\n"
                 + "\n".join(_row(frame=i, loop_us=66500) for i in range(20)))
    app.compare.load("A", p)
    app.compare.load("B", p)
    assert "build unknown" in app.compare.banner.cget("text")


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
