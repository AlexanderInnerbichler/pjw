#!/usr/bin/env python3
"""
PJW - "Please Just Work"
=============================================================================
Every procedure that is KNOWN TO WORK for this project, with guards so the
failures we already debugged cannot silently come back.

    python tools/pjw.py <command>

Commands
    doctor         Full health check: tools, board, configs, sync, artifacts,
                   and IMAGE ALIGNMENT. Run this when anything feels wrong.
    status         Short version of doctor.
    sync           Copy source-of-record (repo) -> model-zoo build copy.
    build          Headless STM32CubeIDE build of the build copy, followed by
                   the post-build steps (ecblob + sign) - see NOTES 8.
    sign           Post-build only: extract the ecblob and sign with -align.
    assets         Convert assets/symbols/*.png into the reel sprite arrays.
    deploy         Regenerate + build + COMPLETE flash (the proven path).
    flash          Four-region flash: app, weights, ecblob, FSBL.
    flash-app      App + weights + ecblob, KEEPING the FSBL already in flash.
    flash-emotion  Emotion network weights -> 0x70400000.
    stock          Flash ST's known-good prebuilt image (hardware bisect).
    check-image    Verify a signed image's payload alignment (default: the
                   current build output).
    capture        Record the firmware's CSV timing telemetry from the ST-LINK
                   virtual COM port into a file, then print a per-face-count
                   summary.  usage: capture [seconds] [outfile.csv]
                   Board must be RUNNING (switch LEFT).
    analyse        Re-run the experiment report (md + plots) over an
                   existing capture.  usage: analyse <file.csv> [label]
    regs           Dump core registers (dev mode only).
    gdb            Load the ELF into RAM under GDB and bracket a hang.
    all            sync + build + flash

=============================================================================
NOTES - hard-won facts. Do not re-derive these.
=============================================================================

### 1. THE BIG ONE: sign with -align  (cost a full day)
The STM32N6 FSBL loads the signed payload from offset 0x400.
STM32_SigningTool_CLI only puts it there when given -align:
    --align : Align the payload to the 0x400 offset ... only for header v2.3
              on STM32N6.
ST's own Makefile and README OMIT this flag. Without it the payload lands at
0x240, the FSBL reads the middle of the code instead of the vector table, and
the app NEVER EXECUTES A SINGLE INSTRUCTION - with no error anywhere: valid
header, verified flash content, byte-identical FSBL, black screen.

    without -align : payload @0x240  SP=0x34100000 PC=0x3401BF95   dead
    ST prebuilt    : payload @0x400  SP=0x34100000 PC=0x3401C031   boots
    with -align    : payload @0x400  SP=0x34100000 PC=0x3401BF95   boots

`doctor` checks that every sign command carries -align AND that the built image
is actually aligned. `flash`/`deploy` REFUSE to program a misaligned image.

### 2. Boot mode (one switch on the DK)
    dev mode        = RIGHT -> flashing / debugging
    boot from flash = LEFT  -> running the firmware
Always power-cycle after changing it.
* "Error: Unable to get core ID" in boot-from-flash is EXPECTED, not a fault.
* In dev mode the core idles in the boot ROM, so PC = 0x1800xxxx means nothing.

### 3. Flash map (external XSPI2 NOR)
    0x70000000  FSBL             FSBL/ai_fsbl.hex (signed, 62,752 B)
    0x70100000  signed app       <proj>_signed.bin
    0x70380000  detector weights network_atonbuf.xSPI2.bin (or network_data.hex)
    0x70400000  emotion weights  emotion_data.hex (412 kB)
    0x71380000  ecblob           ModelZoo/ecblob.bin (CubeIDE build only; the
                                 Makefile build keeps the blobs inside the app)

### 4. NEVER write external flash without -el/--extload
It fails mid-sector ("failed to download Sector[0]") and WEDGES the flash
controller: every later write, even ones that worked seconds earlier, then
fails with "failed to erase memory". Recovery: unplug and replug the USB cable
(a reset press is not enough). Every write in this tool passes -el.

### 5. The model-zoo deploy does a COMPLETE flash
build.py gates --extload and the FSBL/ecblob/weights steps on serial_number,
but line ~447 auto-fills it from the connected board, so with the board
attached everything is flashed. (An earlier note claiming otherwise was wrong.)
Do NOT set stlink_serial_number in the YAML: config validation coerces
004300403234510E37333934 to "inf".

### 6. Things that are NOT the problem (all measured)
Power (LD5 green, 3.28 V, JP2=STLK is fine) - the FSBL (byte-identical to ST's)
- signing header fields - flash content (verified by read-back) - the toolchain
- CubeIDE's version (folder name lies; it self-updated to Eclipse 4.33).

### 7. Diagnostic limits
UART on the ST-LINK VCP produces nothing. A bare ST-LINK_gdbserver cannot load
into secure AXISRAM ("Cannot access memory at 0x34000fa4"). -r32 needs size
0x20, and read-back is board-state flaky; the write-time "Download verified
successfully" is authoritative.

### 8. The CubeIDE build does NOT sign - `build` has to finish the job
The headless build only produces the ELF. Signing, and splitting the ecblob out
of it, are stmaic's post-build steps (extract_ecblob_cmd / make_binary_cmd /
sign_cmd in stmaic_STM32N6570-DK.conf), so they run in `deploy` but not in
`build`. Without them `flash-app` happily programs whatever _signed.bin was left
over from the last deploy - a stale image that verifies fine and boots fine, and
looks exactly like "my code change did nothing". `build` now runs the three
post-build steps itself, and `flash`/`flash-app` refuse to program a
_signed.bin that is older than the ELF.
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
SIGNER = CP_BIN / "STM32_SigningTool_CLI.exe"
EXTLOADER = CP_BIN / "ExternalLoader" / "MX66UW1G45G_STM32N6570-DK.stldr"

REQUIRED_PAYLOAD_OFFSET = 0x400   # see NOTES §1

# --- output ------------------------------------------------------------------
_C = {"g": "\033[32m", "r": "\033[31m", "y": "\033[33m", "c": "\033[36m",
      "d": "\033[90m", "0": "\033[0m"}

_problems: list[str] = []


def head(m): print(f"\n{_C['c']}=== {m} ==={_C['0']}")
def ok(m):   print(f"  {_C['g']}[ OK ]{_C['0']} {m}")
def warn(m): print(f"  {_C['y']}[WARN]{_C['0']} {m}")
def note(m): print(f"  {_C['d']}[info] {m}{_C['0']}")


def bad(m, fix: str | None = None):
    print(f"  {_C['r']}[FAIL]{_C['0']} {m}")
    if fix:
        print(f"         {_C['y']}FIX:{_C['0']} {fix}")
    _problems.append(m)


# --- CubeIDE / plugin discovery (NEWEST wins - never hardcode) ---------------
def find_cubeide() -> Path | None:
    for r in sorted(Path(r"C:\ST").glob("STM32CubeIDE*"), reverse=True):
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
OBJCOPY = newest_plugin("*gnu-tools-for-stm32*", r"tools\bin\arm-none-eabi-objcopy.exe")


# --- flash map ---------------------------------------------------------------
def signed_app() -> Path:
    return OUT / f"{PROJNAME}_signed.bin"


def flash_map() -> list[tuple[str, Path, str | None]]:
    return [
        ("signed app", signed_app(), "0x70100000"),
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

# files that must carry -align in their sign command (NOTES §1)
SIGN_CONFIG_FILES = [
    r"Application\STM32N6570-DK\Makefile",
    r"Application\NUCLEO-N657X0-Q\Makefile",
    r"stmaic_STM32N6570-DK.conf",
    r"stmaic_NUCLEO-N657X0-Q.conf",
]


# --- helpers -----------------------------------------------------------------
def run(cmd, cwd: Path | None = None, timeout: int | None = None):
    p = subprocess.run([str(c) for c in cmd], cwd=str(cwd) if cwd else None,
                       capture_output=True, text=True, errors="replace",
                       timeout=timeout)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def dev_mode() -> str | None:
    _, out = run([PROG, "-c", "port=SWD", "mode=HOTPLUG"])
    m = re.search(r"Device ID\s*:\s*(0x\w+)", out)
    return m.group(1) if m else None


def require_dev_mode() -> bool:
    did = dev_mode()
    if did:
        ok(f"core reachable (Device ID {did}) - dev mode")
        return True
    bad("cannot reach the core",
        "boot switch RIGHT (dev mode), then UNPLUG and REPLUG the USB cable")
    note("in boot-from-flash the debug port is closed - that is normal")
    return False


# ---- GUARD: payload alignment (NOTES §1) ------------------------------------
def payload_offset(path: Path) -> int | None:
    """Offset of the vector table: first place where two consecutive words both
    look like 0x34xxxxxx (initial SP + reset vector in AXISRAM)."""
    try:
        b = path.read_bytes()
    except OSError:
        return None
    def w(o):
        return int.from_bytes(b[o:o + 4], "little") if o + 4 <= len(b) else 0
    for o in range(0, min(0x1000, len(b) - 8), 4):
        if (w(o) >> 24) == 0x34 and (w(o + 4) >> 24) == 0x34:
            return o
    return None


def check_image(path: Path, verbose: bool = True) -> bool:
    """True if the signed image payload is at 0x400. Guards every flash."""
    if not path.exists():
        if verbose:
            bad(f"image missing: {path}", "run: pjw build   (or pjw deploy)")
        return False
    off = payload_offset(path)
    if off is None:
        if verbose:
            bad(f"{path.name}: no vector table found - is this a signed image?")
        return False
    if off == REQUIRED_PAYLOAD_OFFSET:
        if verbose:
            b = path.read_bytes()
            sp = int.from_bytes(b[off:off + 4], "little")
            pc = int.from_bytes(b[off + 4:off + 8], "little")
            ok(f"{path.name}: payload @0x{off:X} (SP=0x{sp:08X} PC=0x{pc:08X})")
        return True
    if verbose:
        bad(f"{path.name}: payload @0x{off:X}, MUST be 0x400 - image will NOT boot",
            "the sign command is missing -align (see NOTES 1); run: pjw doctor")
    return False


def check_image_fresh(verbose: bool = True) -> bool:
    """True if the signed image is at least as new as the ELF it should come
    from. The CubeIDE build stops at the ELF, so a rebuild leaves the previous
    deploy's _signed.bin in place and flashing it looks like a code change that
    did nothing (NOTES 8)."""
    elf, sbin = OUT / f"{PROJNAME}.elf", signed_app()
    if not elf.exists() or not sbin.exists():
        return True                      # check_image already reports the gap
    age = elf.stat().st_mtime - sbin.stat().st_mtime
    if age <= 1.0:
        return True
    if verbose:
        bad(f"{sbin.name} is {age/60:.0f} min OLDER than the ELF - it is a stale image",
            "run: pjw sign   (see NOTES 8)")
    return False


def check_sign_configs(verbose: bool = True) -> bool:
    """Every sign command in the build copy must pass -align."""
    all_ok = True
    for rel in SIGN_CONFIG_FILES:
        f = BUILDCOPY / rel
        if not f.exists():
            continue
        txt = f.read_text(errors="replace")
        cmds = [ln for ln in txt.splitlines()
                if ("ssbl" in ln and "-hv" in ln and "SigningTool" in ln
                    or ("ssbl" in ln and "-hv" in ln and "signer" in ln)
                    or ("ssbl" in ln and "-hv" in ln and "SIGNER" in ln))]
        for ln in cmds:
            if "-align" not in ln:
                all_ok = False
                if verbose:
                    bad(f"{rel}: sign command WITHOUT -align",
                        "run: pjw doctor --fix   (or add -align before -o)")
        if cmds and all_ok and verbose:
            ok(f"{rel}: sign command has -align ({len(cmds)} cmd)")
    return all_ok


def fix_sign_configs() -> int:
    """Insert -align into every sign command that lacks it. Returns count."""
    n = 0
    for rel in SIGN_CONFIG_FILES:
        f = BUILDCOPY / rel
        if not f.exists():
            continue
        txt = f.read_text(errors="replace")
        new = txt.replace("-hv 2.3 -o", "-hv 2.3 -align -o")
        if new != txt:
            f.write_text(new, errors="replace")
            n += txt.count("-hv 2.3 -o")
            ok(f"patched {rel}")
    return n


def prog_write(file: Path, addr: str | None, label: str) -> bool:
    if not file.exists():
        bad(f"{label}: file missing ({file})")
        return False
    cmd = [PROG, "-c", "port=SWD", "mode=HOTPLUG", "-el", EXTLOADER, "-hardRst",
           "-w", file]          # -el ALWAYS - see NOTES 4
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
    if "failed to erase memory" in out:
        note("flash controller may be wedged - UNPLUG and REPLUG the USB cable")
    return False


# --- commands ----------------------------------------------------------------
def _check_tools():
    head("tools")
    if IDE:
        ok(f"CubeIDE: {IDE}")
        ep = IDE_BASE / ".eclipseproduct"
        if ep.exists():
            for line in ep.read_text().splitlines():
                if line.startswith("version="):
                    note(f"Eclipse platform {line.split('=')[1]}  (folder name is NOT the version)")
        note(f"toolchain : {GDB.parents[2].name if GDB else '?'}")
        note(f"gdbserver : {GDBSERVER.parents[2].name if GDBSERVER else '?'}")
    else:
        bad(r"no STM32CubeIDE under C:\ST", "install STM32CubeIDE")
    if PROG.exists():
        _, out = run([PROG, "--version"])
        m = re.search(r"STM32CubeProgrammer v[\d.]+", out)
        ok(f"CubeProgrammer: {m.group(0) if m else 'present'}")
    else:
        bad(f"STM32_Programmer_CLI not found at {PROG}")
    ok("model-zoo venv present") if VENV_PY.exists() else bad(f"venv missing: {VENV_PY}")
    ok("external loader present") if EXTLOADER.exists() else bad(f"loader missing: {EXTLOADER}")


def _check_board():
    head("board")
    did = dev_mode()
    if did:
        ok(f"core reachable (Device ID {did}) => DEV MODE")
    else:
        note("core NOT reachable => BOOT-FROM-FLASH (normal while running) or unpowered")
    _, out = run([PROG, "-l"])
    for line in out.splitlines():
        if "Board Name" in line:
            note(line.strip())
            break


def _check_sync():
    head("source of record vs build copy")
    for rel in SYNC_FILES:
        a, b = VEND / rel, BUILDCOPY / rel
        if not a.exists():
            continue
        if not b.exists():
            bad(f"{rel} missing in build copy", "run: pjw sync")
        elif a.read_bytes() == b.read_bytes():
            ok(f"{rel} in sync")
        else:
            warn(f"{rel} DIFFERS (fine if you are testing another revision)")
            note("run: pjw sync   to push the repo version into the build copy")
    msm = BUILDCOPY / "MiniSlotMachine" / "Src" / "minislotmachine.c"
    ok("MiniSlotMachine present") if msm.exists() else bad("MiniSlotMachine missing", "pjw sync")


def cmd_doctor(fix: bool = False):
    _problems.clear()
    _check_tools()

    head("sign configuration (-align)  <-- the big one")
    if fix:
        n = fix_sign_configs()
        note(f"patched {n} sign command(s)" if n else "nothing to patch")
    if check_sign_configs():
        ok("all sign commands carry -align")

    head("built image alignment + freshness")
    if check_image(signed_app()) and check_image_fresh():
        ok("signed image is not older than the ELF")

    _check_board()
    _check_sync()

    head("build artifacts")
    for label, f, _a in flash_map():
        if f.exists():
            ok(f"{label:<17} {f.stat().st_size/1024:8.1f} KB  {f.name}")
        else:
            bad(f"{label} MISSING", "run: pjw build")
    em = VEND / "Model" / "STM32N6570-DK" / "emotion_data.hex"
    ok("emotion weights hex present") if em.exists() else bad(f"missing {em}")

    head("summary")
    if _problems:
        bad(f"{len(_problems)} problem(s) found - see FIX hints above")
    else:
        ok("everything checks out")


def cmd_status():
    cmd_doctor(fix=False)


def cmd_sync():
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
    # keep the build copy's sign commands correct even after a git checkout there
    if not check_sign_configs(verbose=False):
        warn("build copy sign commands lost -align - repatching")
        fix_sign_configs()
    note("deletions are NOT propagated - remove stale files in the build copy by hand")


def cmd_build():
    head("headless CubeIDE build")
    if not IDE:
        bad("no CubeIDE found")
        return
    if not check_sign_configs(verbose=False):
        warn("sign commands missing -align - patching before build")
        fix_sign_configs()
    note(f"using {IDE}")
    WS.mkdir(parents=True, exist_ok=True)
    _, out = run([IDE, "--launcher.suppressErrors", "-nosplash",
                  "-application", "org.eclipse.cdt.managedbuilder.core.headlessbuild",
                  "-data", WS, "-import", PROJ, "-cleanBuild", f"{PROJNAME}/ModelZoo"])
    for line in out.splitlines():
        if "Build Finished" in line or "error:" in line or "undefined reference" in line:
            note(line.strip())
    elf = OUT / f"{PROJNAME}.elf"
    if not elf.exists():
        bad("no ELF produced")
        return
    ok(f"ELF built ({elf.stat().st_size/1024:.1f} KB)")
    cmd_sign()


def cmd_assets():
    head("reel artwork -> ARGB4444 C arrays")
    script = REPO / "tools" / "mkassets.py"
    if not VENV_PY.exists():
        bad(f"venv missing: {VENV_PY}", "Pillow lives in the model-zoo venv")
        return
    rc, out = run([VENV_PY, script] + sys.argv[2:])
    print(out.rstrip())
    if rc != 0:
        bad("asset conversion failed")


def cmd_sign():
    """stmaic's post-build steps (NOTES 8). The CubeIDE build stops at the ELF;
    without these the flash commands would program the previous deploy's image."""
    head("post-build: ecblob + sign (-align)")
    elf = OUT / f"{PROJNAME}.elf"
    noec = OUT / f"{PROJNAME}_noecblob.bin"
    if not elf.exists():
        bad("no ELF to sign - run: pjw build")
        return
    for tool, what in ((OBJCOPY, "arm-none-eabi-objcopy"), (SIGNER, "STM32_SigningTool_CLI")):
        if not tool or not Path(tool).exists():
            bad(f"{what} not found")
            return

    steps = [
        ([OBJCOPY, "--dump-section", f".flash_section={OUT / 'ecblob.bin'}", elf],
         "ecblob extracted"),
        ([OBJCOPY, "-O", "binary", "--remove-section=.flash_section", elf, noec],
         "raw binary without the ecblob"),
        # -align is NOT optional - NOTES 1
        ([SIGNER, "-s", "-bin", noec, "-nk", "-t", "ssbl", "-hv", "2.3", "-align",
          "-o", signed_app()], "signed with -align"),
    ]
    for cmd, label in steps:
        rc, out = run(cmd, cwd=PROJ)
        if rc != 0:
            bad(f"{label}: failed", out.strip().splitlines()[-1] if out.strip() else None)
            return
        ok(label)

    check_image(signed_app())


def _flash(entries, title: str):
    head(title)
    if not require_dev_mode():
        return
    # GUARD: never program a misaligned image (NOTES 1)
    if any(lbl == "signed app" for lbl, _f, _a in entries):
        if not check_image(signed_app()):
            bad("refusing to flash - the image would not boot")
            return
        # GUARD: never program last deploy's image after a rebuild (NOTES 8)
        if not check_image_fresh():
            bad("refusing to flash - you would not be flashing what you built")
            return
    all_ok = all(prog_write(f, a, lbl) for lbl, f, a in entries)
    print()
    if all_ok:
        ok("all regions verified")
        print("  NEXT: boot switch LEFT, power-cycle.")
    else:
        bad("at least one region failed - do NOT expect the board to boot")


def cmd_flash():
    _flash(flash_map(), "FULL four-region flash (app, weights, ecblob, FSBL)")


def cmd_flash_app():
    note("keeping the FSBL currently in flash")
    _flash([e for e in flash_map() if e[0] != "FSBL"],
           "flash app + weights + ecblob (FSBL untouched)")


def cmd_flash_emotion():
    head("flash emotion weights @0x70400000")
    if not require_dev_mode():
        return
    prog_write(VEND / "Model" / "STM32N6570-DK" / "emotion_data.hex", None,
               "emotion weights (address baked into hex)")


def cmd_stock():
    head("flash ST's known-good prebuilt image (hardware bisect)")
    if not require_dev_mode():
        return
    note("self-contained (FSBL + app + detector weights); does NOT touch 0x70400000")
    if prog_write(VEND / "Binary" / "STM32N6570-DK" / f"{PROJNAME}.hex", None,
                  "ST prebuilt image"):
        print("  NEXT: switch LEFT + power-cycle. Face detection appearing means the")
        print("        BOARD is fine and any failure of our build is software-side.")


def cmd_deploy():
    """The proven path: regenerate + build + complete flash."""
    head("model-zoo deploy (regenerate + build + COMPLETE flash)")
    if not VENV_PY.exists():
        bad(f"venv missing: {VENV_PY}")
        return
    if not require_dev_mode():
        note("the deploy auto-detects the board's serial number; with no board")
        note("reachable it cannot flash properly")
        return
    # GUARD: the deploy signs the image itself - make sure it will use -align
    if not check_sign_configs(verbose=False):
        warn("build copy sign command is missing -align - patching first (NOTES 1)")
        fix_sign_configs()
    _, out = run([VENV_PY, "stm32ai_main.py", "--config-path", "./config_file_examples/",
                  "--config-name", DEPLOY_CFG], cwd=MZ_ROOT / "face_detection")
    for line in out.splitlines():
        if any(k in line for k in ("results ->", "deployment complete", "flashing",
                                   "Error", "error executing", "failed to erase")):
            note(line.strip())
    print()
    if "deployment complete" in out:
        ok("deploy reported completion (FSBL + app + ecblob + weights)")
        # verify what actually got signed/flashed
        check_image(signed_app())
        print("  NEXT: boot switch LEFT, power-cycle.")
    else:
        bad("deploy did NOT complete - see the output above")
        if "failed to erase" in out:
            note("flash controller wedged - UNPLUG and REPLUG the USB cable, then retry")


def cmd_check_image():
    head("signed image alignment check")
    target = Path(sys.argv[2]) if len(sys.argv) > 2 else signed_app()
    note(f"checking {target}")
    if check_image(target):
        ok("image will boot (payload at 0x400)")
    else:
        note("payload MUST start at 0x400; if it is 0x240 the sign command lacks -align")


def cmd_regs():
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


def cmd_gdb():
    head("dev-mode RAM load under GDB (locate a hang)")
    if not require_dev_mode():
        return
    if not GDBSERVER or not GDB:
        bad("gdb / gdbserver not found under the CubeIDE plugins")
        return
    elf = OUT / f"{PROJNAME}.elf"
    if not elf.exists():
        bad("no ELF - run: pjw build")
        return
    note(f"gdbserver: {GDBSERVER.parents[2].name}")
    subprocess.run(["taskkill", "/F", "/IM", "ST-LINK_gdbserver.exe"], capture_output=True)
    time.sleep(1.0)
    logp = Path(r"C:\m\pjw_gdbserver.log")
    logp.parent.mkdir(parents=True, exist_ok=True)
    with logp.open("w") as lf:
        srv = subprocess.Popen([str(GDBSERVER), "-p", "61234", "-l", "1", "-d", "-s",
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
            p = subprocess.run(
                [str(GDB), "-batch", "-ex", "set confirm off", "-ex", "set pagination off",
                 "-ex", "target extended-remote :61234", "-ex", "monitor reset", "-ex", "load",
                 "-ex", "break assert_failed", "-ex", "break CameraPipeline_Init",
                 "-ex", "break LCD_init",
                 "-ex", "continue", "-ex", "bt",
                 "-ex", "continue", "-ex", "bt", str(elf)],
                capture_output=True, text=True, errors="replace", timeout=180)
            for line in ((p.stdout or "") + (p.stderr or "")).splitlines():
                if line.strip():
                    note(line.rstrip())
        except subprocess.TimeoutExpired:
            bad("gdb timed out")
        finally:
            srv.terminate()
            subprocess.run(["taskkill", "/F", "/IM", "ST-LINK_gdbserver.exe"], capture_output=True)
    print()
    note("NOTE: a bare gdbserver cannot load into secure AXISRAM on this target;")
    note("use the CubeIDE GUI debugger instead (Debug As -> STM32 C/C++ Application).")


def cmd_capture():
    """Record the firmware's CSV telemetry from the ST-LINK VCP into a file.

    usage: pjw capture [seconds] [outfile.csv]
    The board must be RUNNING (boot-from-flash / switch LEFT).
    USART1 (PE5/PE6) is the ST-LINK VCP on the DK, confirmed in UM3300.
    """
    head("capture CSV telemetry from the ST-LINK VCP")
    secs = int(sys.argv[2]) if len(sys.argv) > 2 else 30
    outp = Path(sys.argv[3]) if len(sys.argv) > 3 else (REPO / "docs" / "data" / "perf.csv")
    outp.parent.mkdir(parents=True, exist_ok=True)

    try:
        import serial            # pyserial is in the model-zoo requirements
        from serial.tools import list_ports
    except ImportError:
        bad("pyserial not available", "use the model-zoo venv python to run pjw")
        return

    port = None
    for p in list_ports.comports():
        if "STLink" in (p.description or "") or "ST-LINK" in (p.description or ""):
            port = p.device
            break
    if not port:
        bad("no ST-LINK virtual COM port found",
            "is the board connected? (the VCP exists even in boot-from-flash)")
        return
    note(f"port {port} @115200, {secs}s -> {outp}")
    note("board must be RUNNING (switch LEFT). Vary the number of faces while recording.")

    rows = 0
    try:
        with serial.Serial(port, 115200, timeout=1) as ser, outp.open("w", newline="") as f:
            t_end = time.time() + secs
            while time.time() < t_end:
                line = ser.readline().decode("ascii", errors="replace").strip()
                if not line:
                    continue
                f.write(line + "\n")
                if not line.startswith("frame"):
                    rows += 1
    except Exception as e:                     # noqa: BLE001 - report and move on
        bad(f"serial error: {e}")
        return

    if rows:
        ok(f"captured {rows} data rows -> {outp}")
        _summarise_csv(outp)
    else:
        bad("no CSV rows captured")
        note("is the firmware running and streaming? MSM_PerfCsv(1) must be called")
        note("in the superloop, and the board must be in boot-from-flash mode")


def _summarise_csv(path: Path):
    """Timings by face count, plus the game's own numbers.

    Columns are looked up by NAME, not position. The previous version indexed
    them and silently reported ui_us as loop_us once ui_us was inserted before
    it - a capture claimed 45 fps while the board was doing 15.7."""
    import statistics

    NAMES = ("frame faces det_us crop_us emo_us ui_us loop_us fps_x100 "
             "emotion conf chance spins wins").split()
    EMO = ["angry", "disgust", "fear", "happy", "sad", "surprise", "neutral"]

    rows, header = [], None
    for line in path.read_text(errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("frame"):
            header = line.split(",")           # trust the board's own header
            continue
        parts = line.split(",")
        cols = header if header and len(header) == len(parts) else NAMES
        if len(parts) < 7:
            continue
        try:
            rows.append({k: int(v) for k, v in zip(cols, parts)})
        except ValueError:
            continue
    if not rows:
        return

    groups: dict[int, list[dict]] = {}
    for r in rows:
        groups.setdefault(r.get("faces", 0), []).append(r)

    # A win celebration blocks the superloop for its whole duration and lands
    # as one ~900 ms ui_us sample. Six of those in 357 frames pulled the mean
    # ui from 22 ms to 37 ms, which is not a render cost anyone can act on.
    # Median, and count them separately.
    CELEBRATION_US = 200_000
    n_big = sum(1 for r in rows if r.get("ui_us", 0) > CELEBRATION_US)

    head("timing by face count (MEDIAN ms, n = frames)")
    print(f"  {'faces':>5} {'n':>6} {'det':>8} {'crop':>8} {'emo':>8} "
          f"{'ui':>8} {'loop':>8} {'fps':>7}")
    for faces in sorted(groups):
        g = [r for r in groups[faces] if r.get("ui_us", 0) <= CELEBRATION_US]
        if not g:
            continue
        m = lambda k: statistics.median(r.get(k, 0) for r in g) / 1000
        loop = m("loop_us")
        print(f"  {faces:>5} {len(g):>6} {m('det_us'):>8.2f} {m('crop_us'):>8.2f} "
              f"{m('emo_us'):>8.2f} {m('ui_us'):>8.2f} {loop:>8.2f} "
              f"{(1000 / loop if loop else 0):>7.2f}")
    if n_big:
        note(f"{n_big} frame(s) excluded: win celebration, which blocks the "
             f"loop for ~900 ms by design")

    if "emotion" not in rows[0]:
        note("no game columns in this capture - firmware predates them")
        return

    seen = [r for r in rows if r["emotion"] >= 0]
    head("emotion (frames where a face was above the confidence threshold)")
    if not seen:
        print("  none")
    else:
        for i, name in enumerate(EMO):
            n = sum(1 for r in seen if r["emotion"] == i)
            if not n:
                continue
            pct = 100.0 * n / len(seen)
            conf = statistics.mean(r["conf"] for r in seen if r["emotion"] == i)
            bar = "#" * int(pct / 2.5)
            print(f"  {name:<9} {pct:5.1f}%  mean conf {conf:4.0f}%  {bar}")
        print(f"  {'(none)':<9} {100.0 * (len(rows) - len(seen)) / len(rows):5.1f}%"
              f"  of all frames had no usable face")

    SCORE_KEYS = ("s_angry", "s_disgust", "s_fear", "s_happy", "s_sad",
                  "s_surprise", "s_neutral")
    if all(k in rows[0] for k in SCORE_KEYS) and seen:
        head("mean score per class, over frames with a usable face")
        note("a label is only as trustworthy as its margin over the runner-up")
        for i, name in enumerate(EMO):
            v = statistics.mean(r[SCORE_KEYS[i]] for r in seen)
            print(f"  {name:<9} {v:5.1f}  {'#' * int(v / 2)}")
        margins = []
        for r in seen:
            v = sorted((r[k] for k in SCORE_KEYS), reverse=True)
            margins.append(v[0] - v[1])
        print()
        print(f"  winner-to-runner-up margin: median "
              f"{statistics.median(margins):.0f} points, "
              f"{100.0 * sum(1 for m in margins if m < 10) / len(margins):.0f}% "
              f"of calls were within 10")

    ch = [r["chance"] for r in rows]
    spins = rows[-1]["spins"] - rows[0]["spins"]
    wins = rows[-1]["wins"] - rows[0]["wins"]
    head("game")
    print(f"  win chance   {min(ch)}% .. {max(ch)}%   (ended at {ch[-1]}%)")
    if spins > 0:
        print(f"  spins        {spins}")
        print(f"  wins         {wins}  =  {100.0 * wins / spins:.1f}% observed")
        print(f"  expected     {statistics.mean(ch):.1f}% from the mean chance")
    else:
        print("  no spins during this capture")


def cmd_analyse():
    """Re-run the experiment analysis over any capture already on disk."""
    if len(sys.argv) < 3:
        bad("usage: pjw analyse <capture.csv> [label]")
        return
    src = Path(sys.argv[2])
    label = sys.argv[3] if len(sys.argv) > 3 else src.stem
    head(f"analysing {src.name}")
    sys.path.insert(0, str(REPO / "tools"))
    import pjw_experiment
    try:
        for f in pjw_experiment.analyse(src, label):
            ok(f"wrote {f.name}")
    except Exception as e:                              # noqa: BLE001
        bad(f"analysis failed: {e}")


def cmd_all():
    cmd_sync()
    cmd_build()
    cmd_flash()


COMMANDS = {
    "doctor": lambda: cmd_doctor("--fix" in sys.argv),
    "status": cmd_status, "sync": cmd_sync, "build": cmd_build, "sign": cmd_sign,
    "assets": cmd_assets, "deploy": cmd_deploy,
    "flash": cmd_flash, "flash-app": cmd_flash_app, "flash-emotion": cmd_flash_emotion,
    "stock": cmd_stock, "check-image": cmd_check_image, "regs": cmd_regs,
    "gdb": cmd_gdb, "capture": cmd_capture, "analyse": cmd_analyse,
    "all": cmd_all,
}


def main() -> int:
    cmd = (sys.argv[1] if len(sys.argv) > 1 else "help").lower()
    if cmd in ("help", "-h", "--help"):
        print(__doc__)
        return 0
    fn = COMMANDS.get(cmd)
    if not fn:
        print(f"unknown command: {cmd}\n\ncommands: " + ", ".join(COMMANDS))
        return 2
    fn()
    return 1 if _problems else 0


if __name__ == "__main__":
    sys.exit(main())
