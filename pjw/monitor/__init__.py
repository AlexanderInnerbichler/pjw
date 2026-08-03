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
"""
from __future__ import annotations

from .app import Monitor, main

__all__ = ["Monitor", "main"]
