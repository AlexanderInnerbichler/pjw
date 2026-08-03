"""Guard: the test suite must not write into the real data directory.

It did. Four `exp_unit_test_*.csv` files were committed to the firmware
repository, written during a window where the monitor had moved to an instance
attribute but a fixture still patched only the module constant. They are not
captures, and they turn up in the Library looking like experiments.

A test that writes outside its tmp_path is a test that can corrupt the data the
project exists to collect, so this fails the run rather than warning.
"""
from __future__ import annotations

import pytest


@pytest.fixture(autouse=True, scope="session")
def _no_writes_to_real_data():
    from pjw import config

    try:
        data = config.load().data
    except Exception:                                    # noqa: BLE001
        yield                                            # unconfigured; nothing to guard
        return

    before = {p.name for p in data.iterdir()} if data.exists() else set()
    yield
    after = {p.name for p in data.iterdir()} if data.exists() else set()

    created = sorted(after - before)
    assert not created, (
        f"the test suite wrote {len(created)} file(s) into {data}: "
        f"{created[:5]} - fixtures must keep every write inside tmp_path")
