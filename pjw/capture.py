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


def follow(baud: int = 115200) -> int:
    """Print rows as they arrive, until interrupted. No file, no GUI.

    For watching the board while changing something on it - a settings toggle,
    the lighting - without starting a window that would hold the port."""
    try:
        import serial
    except ImportError:
        shell.bad("pyserial not available", "use the model-zoo venv python")
        return 0

    port = find_port()
    if not port:
        shell.bad("no ST-LINK virtual COM port found")
        return 0

    from . import telemetry

    shell.note(f"following {port} @{baud} - Ctrl-C to stop")
    cols, n = telemetry.COLUMNS, 0
    try:
        with serial.Serial(port, baud, timeout=1) as ser:
            while True:
                line = ser.readline().decode("ascii", errors="replace").strip()
                if not line:
                    continue
                if line.startswith("frame"):
                    cols = tuple(c.strip() for c in line.split(","))
                    continue
                row = telemetry.parse_line(line, cols)
                if not row:
                    continue
                n += 1
                emotion = row.get("emotion", -1)
                name = (telemetry.EMOTIONS[emotion] if emotion >= 0 else "-")
                print(f"  {row.get('frame', 0):>8}  "
                      f"loop {row.get('loop_us', 0) / 1000:6.1f}ms  "
                      f"ui {row.get('ui_us', 0) / 1000:5.1f}ms  "
                      f"{name:<9} {row.get('conf', 0):>3}%  "
                      f"chance {row.get('chance', 0):>3}%  "
                      f"{row.get('wins', 0)}/{row.get('spins', 0)}")
    except KeyboardInterrupt:
        shell.ok(f"stopped after {n} rows")
    except Exception as e:                       # noqa: BLE001
        shell.bad(f"serial error: {e}")
    return n


def record(seconds: int, out: Path, baud: int = 115200, meta=None,
           header_key: str = "frame") -> int:
    """Stream rows to `out` verbatim. Returns the number of data rows.

    `meta` is written as a leading comment block so the capture records which
    firmware produced it - see provenance.py."""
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
            if meta:
                from . import provenance
                f.write(provenance.header(meta))
            end = time.time() + seconds
            while time.time() < end:
                line = ser.readline().decode("ascii", errors="replace").strip()
                if not line:
                    continue
                f.write(line + "\n")
                # a data row starts with its first, numeric field; boot
                # messages and the header are recorded but not counted
                if line[:1].isdigit() and not line.startswith(header_key):
                    rows += 1
    except Exception as e:                       # noqa: BLE001 - report and move on
        shell.bad(f"serial error: {e}")
        return rows
    return rows


def default_path(data_dir: Path, label: str | None = None,
                 build: str = "") -> Path:
    """`<label>_<date>_<time>[_<build>].csv`

    The build tag is the signed image's digest where it is known, so two runs
    of the same experiment against different firmware cannot be confused."""
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    slug = "".join(c if c.isalnum() else "_" for c in (label or "capture").lower())
    return data_dir / (f"{slug}_{stamp}" + (f"_{build}" if build else "") + ".csv")
