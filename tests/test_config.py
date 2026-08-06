"""Tests for path resolution on machines that are not the author's.

Both of these were found by CI within a minute of the first public push, and
neither could fire locally: the model zoo is always present here, and tkinter
always installed. That is the whole argument for running the suite somewhere
that has neither.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pjw import config, image, provenance                        # noqa: E402


def _no_modelzoo() -> config.Paths:
    paths = config.load()
    paths.modelzoo = None
    return paths


def test_derived_paths_are_none_without_the_model_zoo():
    """They used to raise `unsupported operand type(s) for /: NoneType`."""
    p = _no_modelzoo()
    assert p.buildcopy is None
    assert p.project_dir is None
    assert p.out is None
    assert p.signed_app is None
    assert p.elf is None
    assert p.venv_python is None


def test_provenance_still_works_without_a_built_image():
    """Recording must not crash on a machine that has never built the firmware.

    This is what actually broke: the monitor asks for the image digest when a
    recording starts, and evaluating that property raised."""
    meta = provenance.snapshot(_no_modelzoo())
    assert "recorded" in meta
    assert "image" not in meta


def test_image_guards_report_instead_of_raising():
    p = _no_modelzoo()
    assert image.check_sign_configs(p, verbose=False) is False
    assert image.check_fresh(p, verbose=False) is True   # nothing built to be stale
    assert image.fix_sign_configs(p) == 0


def test_the_data_layer_imports_without_tkinter():
    """`monitor.state` holds rows and a cursor and draws nothing.

    Importing it used to pull in the window, and therefore tkinter, so the
    whole suite failed to collect on a machine with no GUI libraries.

    Run in a subprocess rather than by patching sys.modules here: evicting and
    re-importing a module in-process hands the rest of the suite a second copy
    of it, and test_state's MAXROWS patch then lands on the wrong one. Which is
    exactly what happened when this test was first written."""
    import subprocess
    import textwrap

    script = textwrap.dedent("""
        import sys
        sys.modules["tkinter"] = None        # as on a machine with no GUI libs
        import pjw.monitor.state, pjw.monitor.recorder, pjw.telemetry
        print("ok")
    """)
    result = subprocess.run([sys.executable, "-c", script],
                            cwd=str(Path(__file__).resolve().parents[1]),
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    assert "ok" in result.stdout


def test_the_checkout_root_is_the_package_parent():
    """REPO must be this checkout, not whatever directory it sits in.

    It was parents[2], correct while the package lived at
    bachelor_firmware/tools/pjw/. Standalone the layout is pjw/pjw/config.py,
    so parents[2] became the desktop: pjw.toml was not found unless the cwd
    happened to be the checkout, `repo` fell back to that parent, and real
    captures were written outside the repository with no commit recorded."""
    assert (config.REPO / "pyproject.toml").exists(), (
        f"REPO={config.REPO} is not the checkout root")
    assert config.REPO == Path(config.__file__).resolve().parents[1]


def test_config_resolves_the_same_from_any_directory(monkeypatch, tmp_path):
    """pjw.toml is found from the checkout, not from the current directory."""
    monkeypatch.chdir(tmp_path)
    assert config.load().repo == config.load(None).repo


def test_repo_and_firmware_come_from_config():
    """Both were derived by counting directories up from config.py, which put
    them at the desktop once this became its own repository."""
    p = config.load()
    assert p.source.get("repo")
    assert p.source.get("firmware")
