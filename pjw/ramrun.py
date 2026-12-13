"""Run an ELF from RAM through the debugger - no flash write, no jumpers.

Development boot only: the boot ROM then waits instead of loading the image
from flash, and the debug port stays open. This loads the ELF into AXISRAM,
points VTOR and SP at its vector table, jumps to Reset_Handler and detaches,
so the firmware runs as if the boot ROM had loaded it. A power cycle brings
back whatever is in flash. Used for every test on 13.12.2026 of the
iot-nucleo project; it saved two jumper changes per iteration.
"""
from __future__ import annotations

import subprocess
import tempfile
import time
from pathlib import Path

from . import flash, shell
from .config import Paths

PORT = 61234


def run(paths: Paths, elf: Path | None = None) -> bool:
    shell.head("run from RAM (no flash write)")
    vt = paths.profile.ram_vector_table
    if vt is None:
        shell.bad(f"profile {paths.profile.name} has no RAM-run support")
        return False
    elf = Path(elf) if elf else paths.elf
    gdb = (paths.toolchain_bin / "arm-none-eabi-gdb.exe") if paths.toolchain_bin else None
    if not (shell.require(elf, "ELF", "run: pjw build")
            and shell.require(paths.gdbserver, "ST-LINK_gdbserver (STM32CubeIDE)")
            and shell.require(gdb, "arm-none-eabi-gdb")):
        return False
    if not flash.require_dev_mode(paths):     # board + boot-pin checks
        return False

    script = (
        "set pagination off\nset confirm off\n"
        f"target remote localhost:{PORT}\n"
        "monitor reset\nload\n"
        f"set *(unsigned int *)0xE000ED08 = 0x{vt:08X}\n"
        f"set $sp = *(unsigned int *)0x{vt:08X}\n"
        "set $pc = Reset_Handler\n"
        "disconnect\nquit\n")
    with tempfile.NamedTemporaryFile("w", suffix=".gdb", delete=False) as f:
        f.write(script)
        gdb_script = Path(f.name)

    # -k: connect under reset; without -e the server exits after the session,
    # which leaves the ST-LINK free (killing it instead once wedged the probe)
    server = subprocess.Popen(
        [str(paths.gdbserver), "-p", str(PORT), "-d", "-k", "-m", "1",
         "--frequency", "4000", "-cp", str(paths.programmer.parent)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(6)                          # the server needs a moment
        rc, out = shell.run([gdb, "-q", "-batch", "-x", gdb_script, elf], timeout=90)
    finally:
        try:
            server.wait(timeout=15)
        except subprocess.TimeoutExpired:
            server.kill()
        gdb_script.unlink(missing_ok=True)

    started = next((ln for ln in out.splitlines() if ln.startswith("Start address")), None)
    if rc != 0 or not started:
        for line in out.strip().splitlines()[-6:]:
            shell.note(line)
        shell.bad("RAM run failed")
        return False
    shell.ok(f"{elf.name} loaded and started ({started.split(',')[0]})")
    shell.note("runs until the next power cycle; flash content is unchanged")
    return True
