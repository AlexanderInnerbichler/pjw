"""Telemetry of the iot-nucleo profile: one CSV row per measurement cycle.

THE IOT SCHEMA LIVES HERE, and only here on the tool side. It must equal
CSV_HEADER in the firmware's App/app_main.c. As with the FER schema, rows are
matched against the header the board prints, by NAME; IOT_COLUMNS is only the
fallback for a capture that never saw a header. The firmware prints the header
at boot and every 16 rows.

Times are milliseconds from ThreadX ticks: 10 ms resolution, and ThreadX time
stands still in Stop, so active_ms is the time awake.
"""
from __future__ import annotations

import statistics
from pathlib import Path

from .telemetry import Row, parse_line

IOT_COLUMNS = (
    "cycle", "boot", "sensor_ms", "link_ms", "connect_ms", "publish_ms",
    "disconnect_ms", "active_ms", "low_power", "ok", "err",
    "ax", "ay", "az", "gx", "gy", "gz", "temp_cdeg", "mqtt_rc", "nx_status",
    "rx_packets", "arp_req_in", "arp_resp_out", "pool_free", "pool_empty",
    "dma_err", "spurious_wakes",
)
HEADER_KEY = IOT_COLUMNS[0]
PHASES = ("sensor_ms", "link_ms", "connect_ms", "publish_ms", "disconnect_ms",
          "active_ms")


def load(path: Path) -> list[Row]:
    """Rows of an IoT capture; non-CSV lines (boot messages) are skipped."""
    lines = [ln.strip() for ln in Path(path).read_text(errors="replace").splitlines()]
    lines = [ln for ln in lines if ln and not ln.startswith("#")]
    header = next((ln for ln in lines if ln.startswith(HEADER_KEY + ",")), None)
    columns = tuple(c.strip() for c in header.split(",")) if header else IOT_COLUMNS
    return [r for r in (parse_line(ln, columns) for ln in lines
                        if not ln.startswith(HEADER_KEY + ",")) if r]


def summary(rows: list[Row]) -> dict:
    if not rows:
        return {"cycles": 0}
    published = [r for r in rows if r.get("mqtt_rc", 1) == 0]
    valid = [r for r in rows if r.get("ok", 0) == 1]
    boots = sorted({r["boot"] for r in rows if "boot" in r})
    phases = {}
    for p in PHASES:
        v = [r[p] for r in published if p in r] or [r[p] for r in rows if p in r]
        if v:
            phases[p] = (min(v), statistics.median(v), max(v))
    return {
        "cycles": len(rows),
        "published": len(published),
        "valid": len(valid),
        "boots": boots,
        "phases": phases,
        "pool_empty_max": max(r.get("pool_empty", 0) for r in rows),
        "spurious_max": max(r.get("spurious_wakes", 0) for r in rows),
    }


def markdown(rows: list[Row], label: str, csv_name: str) -> str:
    s = summary(rows)
    if not s["cycles"]:
        return f"# {label}\n\nNo telemetry rows in `{csv_name}`.\n"
    L = [f"# {label}", "", f"Source: `{csv_name}` (per-cycle CSV, ms from ThreadX ticks, "
         "10 ms resolution; active = awake time).", "",
         "| | |", "|---|---|",
         f"| cycles | {s['cycles']} |",
         f"| published (mqtt_rc 0) | {s['published']} ({100.0 * s['published'] / s['cycles']:.0f} %) |",
         f"| valid readings (ok 1) | {s['valid']} ({100.0 * s['valid'] / s['cycles']:.0f} %) |",
         f"| boots seen | {', '.join(map(str, s['boots']))} |",
         f"| packet pool ran empty (max count) | {s['pool_empty_max']} |",
         f"| spurious wake-ups (max) | {s['spurious_max']} |",
         "", "| phase (published cycles) | min | median | max |", "|---|---|---|---|"]
    for p, (lo, med, hi) in s["phases"].items():
        L.append(f"| {p} | {lo} | {med:g} | {hi} |")
    return "\n".join(L) + "\n"


def write_report(csv_path: Path, label: str) -> Path:
    rows = load(csv_path)
    out = Path(csv_path).with_suffix(".md")
    out.write_text(markdown(rows, label, Path(csv_path).name), encoding="utf-8")
    return out
