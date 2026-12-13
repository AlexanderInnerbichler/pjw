"""IoT telemetry: rows matched by name, header found anywhere, report numbers."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pjw import iot_telemetry as T, profiles                       # noqa: E402

HEADER = ",".join(T.IOT_COLUMNS)


def _row(cycle, boot=1, ok=1, rc=0, active=2500, connect=900):
    v = dict.fromkeys(T.IOT_COLUMNS, 0)
    v.update(cycle=cycle, boot=boot, ok=ok, mqtt_rc=rc, active_ms=active,
             connect_ms=connect, sensor_ms=170, link_ms=1500, pool_free=7)
    return ",".join(str(v[c]) for c in T.IOT_COLUMNS)


def test_schema_starts_with_the_profile_key():
    """capture counts rows by this key; the two must agree."""
    assert T.HEADER_KEY == profiles.IOT_NUCLEO.telemetry_key == "cycle"


def test_boot_messages_are_skipped_and_columns_matched_by_name(tmp_path):
    f = tmp_path / "c.csv"
    f.write_text("# provenance\niot_sensor: period 900 s\n" + HEADER + "\n"
                 + _row(1) + "\n" + _row(2) + "\nmpu6050 init: rc 0\n")
    rows = T.load(f)
    assert [r["cycle"] for r in rows] == [1, 2]
    assert rows[0]["sensor_ms"] == 170


def test_reordered_header_is_honoured(tmp_path):
    cols = list(T.IOT_COLUMNS)
    cols[1], cols[2] = cols[2], cols[1]               # swap boot and sensor_ms
    f = tmp_path / "c.csv"
    f.write_text(",".join(cols) + "\n" + ",".join(["5", "170", "3"] + ["0"] * (len(cols) - 3)) + "\n")
    r = T.load(f)[0]
    assert r["boot"] == 3 and r["sensor_ms"] == 170


def test_summary_counts_resets_failures_and_phases(tmp_path):
    f = tmp_path / "c.csv"
    f.write_text(HEADER + "\n" + "\n".join(
        [_row(1), _row(2, rc=1), _row(3, boot=2, ok=0, active=3000)]) + "\n")
    s = T.summary(T.load(f))
    assert s["cycles"] == 3 and s["published"] == 2 and s["valid"] == 2
    assert s["boots"] == [1, 2]
    assert s["phases"]["active_ms"] == (2500, 2750, 3000)
    md = T.markdown(T.load(f), "test", "c.csv")
    assert "| cycles | 3 |" in md and "| published (mqtt_rc 0) | 2 (67 %) |" in md


def test_nucleo_profile_supports_ram_run():
    assert profiles.IOT_NUCLEO.ram_vector_table == 0x34180400
    assert profiles.FER_DK.ram_vector_table is None
