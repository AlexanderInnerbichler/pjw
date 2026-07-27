#!/usr/bin/env python3
"""
PJW - "Please Just Work"
=============================================================================
One place for every procedure that is KNOWN TO WORK for this project, so the
working setup never has to be rediscovered.

    python tools/pjw.py <command>

Commands
    status         Tools, board connection, boot mode, sync state, artifacts.
                   START HERE.
    sync           Copy source-of-record (repo) -> model-zoo build copy.
    build          Headless STM32CubeIDE build of the build copy.
    flash          FULL four-region flash: app, weights, ecblob, FSBL.
    flash-app      App + weights + ecblob, KEEPING the FSBL already in flash.
                   (Use when a known-good FSBL is present and you do not want
                   to replace it.)
    flash-emotion  Emotion network weights -> 0x70400000.
    stock          Flash ST's known-good prebuilt image (hardware bisect).
    deploy         Model-zoo deploy: regenerate + build + COMPLETE flash. This is
                   the exact procedure that worked in June - prefer it.
    regs           Dump core registers (dev mode only).
    gdb            Load the ELF into RAM in dev mode under GDB and bracket where
                   the firmware hangs (breakpoints on assert_failed /
                   CameraPipeline_Init / LCD_init).
    all            sync + build + flash

-----------------------------------------------------------------------------
NOTES - hard-won facts. Do not re-derive these.
-----------------------------------------------------------------------------
BOOT MODE (one switch on the DK selects it):
    dev mode        = switch RIGHT -> flashing / debugging
    boot from flash = switch LEFT  -> running the firmware
  Always power-cycle (unplug/replug USB) after changing it; after a firmware
  hang a reset alone may not free the debug port.

* In BOOT-FROM-FLASH the SWD port is CLOSED. "Error: Unable to get core ID" is
  EXPECTED there and does NOT mean the board is broken.
* In DEV mode the core idles in the boot ROM, so PC = 0x1800xxxx is NORMAL and
  proves nothing.

FLASH MAP (external XSPI2 NOR):
    0x70000000  FSBL             FSBL/ai_fsbl.hex (signed, ~62 kB)
    0x70100000  signed app       <proj>_signed.bin
    0x70380000  detector weights network_atonbuf.xSPI2.bin
    0x70400000  emotion weights  emotion_data.hex (412 kB)
    0x71380000  ecblob           ModelZoo/ecblob.bin (epoch-controller blobs)

MODEL-ZOO DEPLOY (common/stm32ai_local/build.py) - HOW IT ACTUALLY BEHAVES:
  --extload and the FSBL/ecblob/weights steps are gated on serial_number
  (lines ~506 and ~527), BUT line ~447 auto-fills it from the connected board:
      serial_number = found if not serial_number else serial_number
  so with the board attached the deploy performs a COMPLETE flash (FSBL + signed
  app + ecblob + weights). This is the procedure that worked in June.
  An earlier note in this file claimed the deploy only wrote the signed app -
  that was WRONG and has been retracted. Proof: running the deploy's own flash
  command without -el fails instantly ("failed to download Sector[0]"), so a
  working June flash must have used the loader.
  Note: do NOT set stlink_serial_number in the YAML - config validation coerces
  004300403234510E37333934 to "inf" (E37 parses as scientific notation), which is
  worse than leaving it unset and letting auto-detection work.

CUBEIDE'S FOLDER NAME IS NOT ITS VERSION. C:\\ST\\STM32CubeIDE_1.16.0 was updated
in place through CubeIDE's own updater and is actually much newer (Eclipse
platform 4.33.0). Tools are therefore resolved by NEWEST plugin directory, never
by a hardcoded path - the stale path made an earlier GDB attempt use gdbserver
2.2.100 when 2.2.200 was installed.

NEVER write to external flash without -el/--extload. STM32_Programmer_CLI will
start the operation and fail mid-sector ("Error: failed to download Sector[0]"),
which leaves the XSPI flash controller wedged: every subsequent write - even ones
that worked seconds earlier - then fails with "Error: failed to erase memory".
RECOVERY: unplug and replug the USB cable (a reset press is not enough), stay in
dev mode, and retry.

OTHER DEAD ENDS: the app printf()s to USART1 (PE5/PE6) but nothing appears on the
ST-LINK VCP, so UART silence is not evidence. Dev-mode GDB could not load the app
("Cannot access memory at address 0x34000fa4" = AXISRAM1_S @0x34000400).
STM32_Programmer_CLI -r32 fails with size 0x10 (use 0x20) and read-back is
board-state flaky; the write-time "Download verified successfully" is
authoritative.

POWER: LD5 green = 5 V rail OK. JP2 selects the 5 V source and the inputs are NOT
OR-ed: STLK = CN6/ST-LINK (default), USB1 = CN18 (up to 3 A), 5V_VIN = CN8.
=============================================================================
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

# --- paths -------------------------------------------------------------------
REPO = Path(__file__).resolve().parent.parent
VEND = REPO / "firmware" / "STM32N6-FaceDetection"
MZ_ROOT = Path(r"C:\Users\alexi\Desktop\stm32ai-modelzoo-services")
BUILDCOPY = MZ_ROOT / "application_code" / "face_detection" / "STM32N6"
PROJ = BUILDCOPY / "Application" / "STM32N6570-DK" / "STM32CubeIDE"
OUT = PROJ / "ModelZoo"
PROJNAME = "STM32N6570-DK_GettingStarted_FaceDetection"
WS = Path(r"C:\m\ws_pjw")
VENV_PY = MZ_ROOT / ".venv" / "Scripts" / "python.exe"
DEPLOY_CFG = "deployment_fd_n6_blazeface.yaml"

CP_BIN = Path(r"C:\Program Files\STMicroelectronics\STM32Cube\STM32CubeProgrammer\bin")
PROG = CP_BIN / "STM32_Programmer_CLI.exe"
EXTLOADER = CP_BIN / "ExternalLoader" / "MX66UW1G45G_STM32N6570-DK.stldr"

# --- colours / output --------------------------------------------------------
_C = {"g": "\033[32m", "r": "\033[31m", "c": "\033[36m", "d": "\033[90m", "0": "\033[0m"}


def head(m: str) -> None:
    print(f"\n{_C['c']}=== {m} ==={_C['0']}")


def ok(m: str) -> None:
    print(f"  {_C['g']}[ OK ]{_C['0']} {m}")


def bad(m: str) -> None:
    print(f"  {_C['r']}[FAIL]{_C['0']} {m}")


def note(m: str) -> None:
    print(f"  {_C['d']}[info] {m}{_C['0']}")


# --- CubeIDE / plugin discovery (NEWEST wins - never hardcode) ---------------
def find_cubeide() -> Path | None:
    roots = sorted(Path(r"C:\ST").glob("STM32CubeIDE*"), reverse=True)
    for r in roots:
        exe = r / "STM32CubeIDE" / "stm32cubeide.exe"
        if exe.exists():
            return exe
    return None


IDE = find_cubeide()
IDE_BASE = IDE.parent if IDE else None


def newest_plugin(pattern: str, rel: str) -> Path | None:
    if not IDE_BASE:
        return None
    for d in sorted((IDE_BASE / "plugins").glob(pattern), reverse=True):
        exe = d / rel
        if exe.exists():
            return exe
    return None


GDB = newest_plugin("*gnu-tools-for-stm32*", r"tools\bin\arm-none-eabi-gdb.exe")
GDBSERVER = newest_plugin("*stlink-gdb-server*", r"tools\bin\ST-LINK_gdbserver.exe")


# --- flash map ---------------------------------------------------------------
def flash_map() -> list[tuple[str, Path, str | None]]:
    """(label, file, address or None when the address is inside the hex)."""
    return [
        ("signed app", OUT / f"{PROJNAME}_signed.bin", "0x70100000"),
        ("detector weights", BUILDCOPY / "Model" / "STM32N6570-DK" / "network_atonbuf.xSPI2.bin", "0x70380000"),
        ("ecblob", OUT / "ecblob.bin", "0x71380000"),
        ("FSBL", BUILDCOPY / "FSBL" / "ai_fsbl.hex", None),
    ]


SYNC_FILES = [
    r"Application\STM32N6570-DK\Src\main.c",
    r"Application\STM32N6570-DK\Inc\gt911_conf.h",
    r"Application\STM32N6570-DK\STM32CubeIDE\.project",
    r"Application\STM32N6570-DK\STM32CubeIDE\.cproject",
]


# --- helpers -----------------------------------------------------------------
def run(cmd: list[str], cwd: Path | None = None) -> tuple[int, str]:
    p = subprocess.run([str(c) for c in cmd], cwd=str(cwd) if cwd else None,
                       capture_output=True, text=True, errors="replace")
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def dev_mode() -> str | None:
    """Return the Device ID if the core is reachable (dev mode), else None."""
    _, out = run([PROG, "-c", "port=SWD", "mode=HOTPLUG"])
    m = re.search(r"Device ID\s*:\s*(0x\w+)", out)
    return m.group(1) if m else None


def require_dev_mode() -> bool:
    did = dev_mode()
    if did:
        ok(f"core reachable (Device ID {did}) - dev mode")
        return True
    bad("cannot reach the core")
    print()
    print("  FIX: set the boot switch to the RIGHT (dev mode), then UNPLUG and")
    print("       REPLUG the USB cable, then re-run.")
    print("  (In boot-from-flash the debug port is closed - that is normal.)")
    return False


def prog_write(file: Path, addr: str | None, label: str) -> bool:
    if not file.exists():
        bad(f"{label}: file missing ({file})")
        return False
    cmd = [PROG, "-c", "port=SWD", "mode=HOTPLUG", "-el", EXTLOADER, "-hardRst", "-w", file]
    if addr:
        cmd.append(addr)
    cmd.append("-v")
    _, out = run(cmd)
    if "Download verified successfully" in out:
        ok(f"{label} -> {addr or '(address in hex)'}")
        return True
    bad(f"{label} -> {addr or '(address in hex)'}")
    for line in out.splitlines():
        if "Error" in line:
            note(line.strip())
    return False


# --- commands ----------------------------------------------------------------
def cmd_status() -> None:
    head("tools")
    if IDE:
        ok(f"CubeIDE exe: {IDE}")
        ep = IDE_BASE / ".eclipseproduct"
        if ep.exists():
            for line in ep.read_text().splitlines():
                if line.startswith("version="):
                    note(f"Eclipse platform {line.split('=')[1]}  <-- folder name is NOT the version")
        note(f"toolchain : {GDB.parents[2].name if GDB else '?'}")
        note(f"gdbserver : {GDBSERVER.parents[2].name if GDBSERVER else '?'}")
    else:
        bad(r"no STM32CubeIDE found under C:\ST")

    if PROG.exists():
        _, out = run([PROG, "--version"])
        m = re.search(r"STM32CubeProgrammer v[\d.]+", out)
        ok(f"CubeProgrammer: {m.group(0) if m else 'present'}")
    else:
        bad(f"STM32_Programmer_CLI not found at {PROG}")
    ok("model-zoo venv present") if VENV_PY.exists() else bad(f"venv missing: {VENV_PY}")
    ok("external loader present") if EXTLOADER.exists() else bad(f"loader missing: {EXTLOADER}")

    head("board")
    did = dev_mode()
    if did:
        ok(f"core reachable (Device ID {did}) => DEV MODE")
    else:
        note("core NOT reachable => BOOT-FROM-FLASH (normal while running) or unpowered")
    _, out = run([PROG, "-l"])
    for line in out.splitlines():
        if "Board Name" in line or "ST-LINK SN" in line:
            note(line.strip())
            if "Board Name" in line:
                break

    head("source of record vs build copy")
    for rel in SYNC_FILES[:1] + SYNC_FILES[2:]:
        a, b = VEND / rel, BUILDCOPY / rel
        if not b.exists():
            bad(f"{rel} missing in build copy")
        elif a.exists() and a.read_bytes() == b.read_bytes():
            ok(f"{rel} in sync")
        else:
            bad(f"{rel} DIFFERS -> run: pjw sync")
    msm = BUILDCOPY / "MiniSlotMachine" / "Src" / "minislotmachine.c"
    ok("MiniSlotMachine present in build copy") if msm.exists() else bad("MiniSlotMachine missing -> pjw sync")

    head("build artifacts")
    for label, f, _addr in flash_map():
        if f.exists():
            ok(f"{label:<17} {f.stat().st_size/1024:8.1f} KB  {f.name}")
        else:
            bad(f"{label} MISSING -> run: pjw build   ({f})")
    em = VEND / "Model" / "STM32N6570-DK" / "emotion_data.hex"
    ok("emotion weights hex present") if em.exists() else bad(f"emotion weights hex missing: {em}")


def cmd_sync() -> None:
    head("sync source-of-record -> build copy")
    for rel in SYNC_FILES:
        a, b = VEND / rel, BUILDCOPY / rel
        if a.exists():
            b.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(a, b)
            ok(rel)
        else:
            note(f"skip (absent): {rel}")
    for sub in ("MiniSlotMachine", r"STM32Cube_FW_N6\Drivers\BSP\Components\gt911"):
        src, dst = VEND / sub, BUILDCOPY / sub
        if src.exists():
            shutil.copytree(src, dst, dirs_exist_ok=True)
            ok(f"{sub}/")
    mdir = VEND / "Model" / "STM32N6570-DK"
    for name in ("emotion.c", "emotion.h", "stai_emotion.c", "stai_emotion.h",
                 "emotion_ecblobs.h", "emotion_data.xSPI2.bin", "emotion_data.hex"):
        if (mdir / name).exists():
            shutil.copy2(mdir / name, BUILDCOPY / "Model" / "STM32N6570-DK" / name)
    ok("emotion network files")
    note("deletions are NOT propagated - remove stale files in the build copy by hand")


def cmd_build() -> None:
    head("headless CubeIDE build")
    if not IDE:
        bad("no CubeIDE found")
        return
    note(f"using {IDE}")
    WS.mkdir(parents=True, exist_ok=True)
    rc, out = run([IDE, "--launcher.suppressErrors", "-nosplash",
                   "-application", "org.eclipse.cdt.managedbuilder.core.headlessbuild",
                   "-data", WS, "-import", PROJ, "-cleanBuild", f"{PROJNAME}/ModelZoo"])
    for line in out.splitlines():
        if "Build Finished" in line or "error:" in line or "undefined reference" in line:
            note(line.strip())
    elf = OUT / f"{PROJNAME}.elf"
    ok(f"ELF built ({elf.stat().st_size/1024:.1f} KB)") if elf.exists() else bad("no ELF produced")


def _flash(entries, title: str) -> None:
    head(title)
    if not require_dev_mode():
        return
    all_ok = all(prog_write(f, a, label) for label, f, a in entries)
    print()
    if all_ok:
        ok("all regions verified")
        print("  NEXT: boot switch LEFT, power-cycle, and the app should run.")
    else:
        bad("at least one region failed - do NOT expect the board to boot")


def cmd_flash() -> None:
    _flash(flash_map(), "FULL four-region flash (app, weights, ecblob, FSBL)")


def cmd_flash_app() -> None:
    entries = [e for e in flash_map() if e[0] != "FSBL"]
    note("keeping the FSBL currently in flash (not overwriting it)")
    _flash(entries, "flash app + weights + ecblob (FSBL untouched)")


def cmd_flash_emotion() -> None:
    head("flash emotion weights @0x70400000")
    if not require_dev_mode():
        return
    prog_write(VEND / "Model" / "STM32N6570-DK" / "emotion_data.hex", None,
               "emotion weights (address baked into hex = 0x70400000)")


def cmd_stock() -> None:
    head("flash ST's known-good prebuilt image (hardware bisect)")
    if not require_dev_mode():
        return
    note("self-contained (FSBL + app + detector weights); does NOT touch 0x70400000")
    if prog_write(VEND / "Binary" / "STM32N6570-DK" / f"{PROJNAME}.hex", None, "ST prebuilt image"):
        print("  NEXT: switch LEFT + power-cycle. Face detection appearing means the")
        print("        BOARD is fine and any failure of our build is software/toolchain.")


def cmd_deploy() -> None:
    """The June procedure: regenerate + build + complete flash, in one step."""
    head("model-zoo deploy (regenerate + build + COMPLETE flash)")
    if not VENV_PY.exists():
        bad(f"venv missing: {VENV_PY}")
        return
    if not require_dev_mode():
        note("the deploy auto-detects the board's serial number; without a reachable")
        note("board it cannot flash (and would skip the loader entirely).")
        return
    rc, out = run([VENV_PY, "stm32ai_main.py", "--config-path", "./config_file_examples/",
                   "--config-name", DEPLOY_CFG], cwd=MZ_ROOT / "face_detection")
    for line in out.splitlines():
        if any(k in line for k in ("results ->", "deployment complete", "flashing",
                                   "Error", "error executing")):
            note(line.strip())
    print()
    if "deployment complete" in out:
        ok("deploy reported completion (FSBL + app + ecblob + weights)")
        print("  NEXT: boot switch LEFT, power-cycle.")
    else:
        bad("deploy did not report completion - check the output above")


def cmd_regs() -> None:
    head("core registers (dev mode only)")
    if not require_dev_mode():
        return
    _, out = run([PROG, "-c", "port=SWD", "mode=HOTPLUG", "-coreReg"])
    for line in out.splitlines():
        if re.match(r"\s*(PC|LR|SP|XPSR|MSP|PSP)\s*=", line):
            note(line.strip())
    print()
    note("PC 0x1800xxxx = boot ROM idling (NORMAL in dev mode, proves nothing)")
    note("PC 0x34xxxxxx = the application is executing from AXISRAM")


def cmd_gdb() -> None:
    """Load the app into RAM in dev mode and bracket where it hangs."""
    head("dev-mode RAM load under GDB (locate a hang)")
    if not require_dev_mode():
        return
    if not GDBSERVER:
        bad("no ST-LINK_gdbserver found")
        return
    if not GDB:
        bad("no arm-none-eabi-gdb found")
        return
    elf = OUT / f"{PROJNAME}.elf"
    if not elf.exists():
        bad("no ELF - run: pjw build")
        return
    note(f"gdbserver: {GDBSERVER.parents[2].name}")

    # a stale server holds port 61234 and makes gdb time out
    subprocess.run(["taskkill", "/F", "/IM", "ST-LINK_gdbserver.exe"],
                   capture_output=True, text=True)
    time.sleep(1.0)

    logp = Path(r"C:\m\pjw_gdbserver.log")
    logp.parent.mkdir(parents=True, exist_ok=True)
    with logp.open("w") as lf:
        srv = subprocess.Popen(
            [str(GDBSERVER), "-p", "61234", "-l", "1", "-d", "-s",
             "-cp", str(CP_BIN), "-m", "1", "-g"],
            stdout=lf, stderr=subprocess.STDOUT)
        time.sleep(5.0)
        if srv.poll() is not None:
            bad("gdbserver exited immediately")
            for line in logp.read_text(errors="replace").splitlines()[-8:]:
                note(line)
            return
        ok("gdbserver listening on :61234")

        try:
            cmd = [str(GDB), "-batch",
                   "-ex", "set confirm off", "-ex", "set pagination off",
                   "-ex", "target extended-remote :61234",
                   "-ex", "monitor reset",
                   "-ex", "load",
                   "-ex", "echo === LOADED ===\\n",
                   "-ex", "break assert_failed",
                   "-ex", "break CameraPipeline_Init",
                   "-ex", "break LCD_init",
                   "-ex", "continue", "-ex", "echo === STOP 1 ===\\n", "-ex", "bt",
                   "-ex", "continue", "-ex", "echo === STOP 2 ===\\n", "-ex", "bt",
                   "-ex", "continue", "-ex", "echo === STOP 3 ===\\n", "-ex", "bt",
                   str(elf)]
            p = subprocess.run(cmd, capture_output=True, text=True,
                               errors="replace", timeout=180)
            for line in ((p.stdout or "") + (p.stderr or "")).splitlines():
                if line.strip():
                    note(line.rstrip())
        except subprocess.TimeoutExpired:
            bad("gdb timed out (>180 s)")
        finally:
            srv.terminate()
            subprocess.run(["taskkill", "/F", "/IM", "ST-LINK_gdbserver.exe"],
                           capture_output=True, text=True)

    print()
    note("A breakpoint that IS reached means init got that far; the first one never")
    note("reached brackets the hang. 'Cannot access memory at 0x34000xxx' instead")
    note("means the debugger cannot touch AXISRAM (N6 dev-mode debug setup issue).")


def cmd_all() -> None:
    cmd_sync()
    cmd_build()
    cmd_flash()


COMMANDS = {
    "status": cmd_status, "sync": cmd_sync, "build": cmd_build,
    "flash": cmd_flash, "flash-app": cmd_flash_app, "flash-emotion": cmd_flash_emotion,
    "stock": cmd_stock, "deploy": cmd_deploy, "regs": cmd_regs, "gdb": cmd_gdb,
    "all": cmd_all,
}


def main() -> int:
    cmd = (sys.argv[1] if len(sys.argv) > 1 else "help").lower()
    if cmd in ("help", "-h", "--help"):
        print(__doc__)
        return 0
    fn = COMMANDS.get(cmd)
    if not fn:
        print(f"unknown command: {cmd}\n")
        print("commands: " + ", ".join(COMMANDS))
        return 2
    fn()
    return 0


if __name__ == "__main__":
    sys.exit(main())
