"""Recording telemetry from the ST-LINK virtual COM port.

The board must be RUNNING (boot-from-flash) and `csv telemetry` must be on in
the SETTINGS screen - it defaults to off, because the printf is blocking and
costs real time on every frame it runs.
"""
from __future__ import annotations

import time
from datetime import datetime
from pathlib import Path

from . import shell


def find_port() -> str | None:
    try:
        from serial.tools import list_ports
    except ImportError:
        return None
    for p in list_ports.comports():
        blurb = (p.description or "") + (p.manufacturer or "")
        if any(k in blurb for k in ("STLink", "ST-LINK", "STMicro")):
            return p.device
    return None


def record(seconds: int, out: Path, baud: int = 115200) -> int:
    """Stream rows to `out` verbatim. Returns the number of data rows."""
    try:
        import serial
    except ImportError:
        shell.bad("pyserial not available", "use the model-zoo venv python")
        return 0

    port = find_port()
    if not port:
        shell.bad("no ST-LINK virtual COM port found",
                  "is the board plugged in? the VCP exists in either boot mode")
        return 0

    out.parent.mkdir(parents=True, exist_ok=True)
    shell.note(f"port {port} @{baud}, {seconds}s -> {out}")
    shell.note("board must be RUNNING and `csv telemetry` ON in SETTINGS")

    rows = 0
    try:
        with serial.Serial(port, baud, timeout=1) as ser, \
                out.open("w", newline="", encoding="utf-8") as f:
            end = time.time() + seconds
            while time.time() < end:
                line = ser.readline().decode("ascii", errors="replace").strip()
                if not line:
                    continue
                f.write(line + "\n")
                if not line.startswith("frame"):
                    rows += 1
    except Exception as e:                       # noqa: BLE001 - report and move on
        shell.bad(f"serial error: {e}")
        return rows
    return rows


def default_path(data_dir: Path, label: str | None = None) -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    slug = "".join(c if c.isalnum() else "_" for c in (label or "capture").lower())
    return data_dir / f"{slug}_{stamp}.csv"
