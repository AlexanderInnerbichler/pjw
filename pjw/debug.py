"""Low-level board poking. Dev mode only."""
from __future__ import annotations

from . import shell
from .config import Paths


def regs(paths: Paths, raw: bool = False) -> None:
    """Core registers. Note that in dev mode the core idles in the boot ROM,
    so a PC of 0x1800xxxx means nothing at all - it is not your code."""
    shell.head("core registers")
    if not shell.require(paths.programmer, "STM32_Programmer_CLI"):
        return
    _rc, out = shell.run([paths.programmer, "-c", "port=swd", "mode=HOTPLUG",
                          "-rst", "-r32", "0xE000ED00", "0x20"], timeout=40)
    if raw:
        print(out)
        return
    shown = False
    for line in out.splitlines():
        if any(k in line for k in ("0x", "Error", "Device ID")):
            shell.note(line.strip())
            shown = True
    if not shown:
        shell.bad("no register output - is the board in dev mode?")
