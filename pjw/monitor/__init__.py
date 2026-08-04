"""Live telemetry dashboard for the STM32N6570-DK FER firmware.

Reads the CSV rows that MSM_PerfCsv() streams over the ST-LINK virtual COM
port (USART1 / PE5-PE6, which UM3300 confirms is the VCP) and shows them live -
or replays a recording, through exactly the same panels.

    pjw monitor [--port COMx] [--baud 115200] [--replay capture.csv]

The board must be RUNNING (boot-from-flash, switch LEFT) and `csv telemetry`
must be ON in SETTINGS. The port is found automatically and reconnects on its
own if the board is reset or re-plugged.

The row schema is NOT defined here. It lives in `telemetry`, is checked against
the firmware's own printed header by a test, and is imported by every tool that
reads a row.

`Monitor` is imported lazily. Importing it eagerly meant `monitor.state` -
which holds rows and a cursor and draws nothing - could not be imported without
tkinter, so the whole test suite failed to collect on a machine with no GUI
libraries. CI found that within a minute of the first push.
"""
from __future__ import annotations

__all__ = ["Monitor", "main"]


def __getattr__(name: str):
    if name in __all__:
        from . import app

        return getattr(app, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
