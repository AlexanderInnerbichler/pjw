"""Programming the board.

Every write passes `-el`. Writing external flash without the external loader
fails mid-sector and WEDGES the flash controller: every later write, including
ones that worked seconds earlier, then fails with "failed to erase memory", and
the only recovery is unplugging the USB cable. See NOTES.md.
"""
from __future__ import annotations

from pathlib import Path

from . import image, shell
from .config import Paths

#: label, file (relative to a resolver), address. None address = baked into the hex.
#: The fer-dk map; every profile carries its own - see profiles.py.
FLASH_MAP = (
    ("signed app",       "signed_app",       "0x70100000"),
    ("detector weights", "detector_weights", "0x70380000"),
    ("ecblob",           "ecblob",           "0x71380000"),
    ("FSBL",             "fsbl",             None),
)


def _resolve(paths: Paths, key: str) -> Path:
    # Lazy: a CMake profile has no build copy, and evaluating the model-zoo
    # entries eagerly would raise on `None / str` before reaching its own key.
    return {
        "signed_app": lambda: paths.signed_app,
        "detector_weights": lambda: paths.buildcopy / "Model" / "STM32N6570-DK"
                                    / "network_atonbuf.xSPI2.bin",
        "ecblob": lambda: paths.out / "ecblob.bin",
        "fsbl": lambda: paths.buildcopy / "FSBL" / "ai_fsbl.hex",
        "emotion_weights": lambda: paths.firmware / "Model" / "STM32N6570-DK"
                                   / "emotion_data.hex",
        "stock": lambda: paths.firmware / "Binary" / "STM32N6570-DK"
                         / "STM32N6570-DK_GettingStarted_FaceDetection.hex",
    }[key]()


def _fer_only(paths: Paths, what: str) -> bool:
    if paths.profile.name == "fer-dk":
        return True
    shell.bad(f"`{what}` belongs to the fer-dk project, not {paths.profile.name}")
    return False


def dev_mode(paths: Paths) -> str | None:
    """Board identification string, or None if the debug port is closed.

    In boot-from-flash the port is closed and "Unable to get core ID" is
    expected, not a fault."""
    if not paths.programmer:
        return None
    rc, out = shell.run([paths.programmer, "-c", "port=swd", *paths.profile.connect],
                        timeout=40)
    return out if "Device ID" in out else None


def probe_boards(paths: Paths) -> list[str]:
    """Board names the ST-LINK reports. Asks the probe, not the core, so it
    answers in every boot mode."""
    if not paths.programmer:
        return []
    _rc, out = shell.run([paths.programmer, "-l", "st-link"], timeout=30)
    return [ln.split(":", 1)[1].strip() for ln in out.splitlines()
            if "Board Name" in ln]


def require_dev_mode(paths: Paths) -> bool:
    if not shell.require(paths.programmer, "STM32_Programmer_CLI"):
        return False
    # Checked BEFORE anything else: run from the wrong directory, pjw once
    # picked up another project's pjw.toml and was about to write that
    # project's four regions, with the other board's external loader, to
    # this board. A wrong loader is exactly what wedges the flash controller.
    boards = probe_boards(paths)
    if boards and all(b == "-" for b in boards):
        # SN, firmware and board all read "-" while another process holds
        # the probe - seen after killing a gdbserver with taskkill /F.
        shell.bad("the ST-LINK is held by another program (SN and board read '-') - refusing",
                  "close debuggers/CubeIDE/CubeProgrammer; if none, UNPLUG and REPLUG USB")
        return False
    if boards and paths.profile.board not in boards:
        shell.bad(f"ST-LINK reports {', '.join(boards)}, but profile "
                  f"{paths.profile.name} is for {paths.profile.board} - refusing",
                  "check which pjw.toml was loaded: `pjw config`")
        return False
    out = dev_mode(paths)
    if not out:
        shell.bad("cannot reach the core",
                  paths.profile.dev_boot_hint)
        shell.note("in boot-from-flash the debug port is closed - that is normal")
        return False
    if "mode=UR" in paths.profile.connect:
        # Under reset the core answers in EITHER boot mode, so reaching it
        # proves nothing about the jumpers - and writing external flash from
        # flash boot fails with "failed to erase memory" and wedges the
        # controller (happened twice on the Nucleo, 13.12.2026). The boot
        # pins themselves are readable, so read them and refuse.
        return require_boot_pins(paths)
    shell.ok("core reachable - dev mode")
    return True


def read_boot_pins(paths: Paths) -> int | None:
    """SYSCFG_BOOTSR (bit 0 BOOT0, bit 1 BOOT1), or None if unreadable.

    Unreadable is itself an answer: in flash boot the boot ROM closes the
    debug port before the read gets through."""
    addr = paths.profile.boot_status_reg
    _rc, out = shell.run([paths.programmer, "-c", "port=swd", *paths.profile.connect,
                          "-r32", f"0x{addr:08X}", "4"], timeout=40)
    for line in out.splitlines():
        if line.strip().lower().startswith(f"0x{addr:08x}"):
            try:
                return int(line.split(":", 1)[1].split()[0], 16)
            except (IndexError, ValueError):
                return None
    return None


def require_boot_pins(paths: Paths) -> bool:
    pins = read_boot_pins(paths)
    if pins is None:
        shell.bad("boot pins unreadable - the board is in FLASH boot; refusing to write",
                  paths.profile.dev_boot_hint)
        return False
    boot0, boot1 = pins & 1, (pins >> 1) & 1
    if boot0 == 0 and boot1 == 1:
        shell.ok(f"boot pins BOOT0=0 BOOT1=1 (SYSCFG_BOOTSR=0x{pins:X}) - dev boot")
        return True
    shell.bad(f"boot pins BOOT0={boot0} BOOT1={boot1} (SYSCFG_BOOTSR=0x{pins:X}), "
              "dev boot needs BOOT0=0 BOOT1=1 - refusing to write",
              paths.profile.dev_boot_hint)
    return False


def program(paths: Paths, file: Path, addr: str | None, label: str) -> bool:
    if not file.exists():
        shell.bad(f"{label}: missing {file.name}", "run: pjw build")
        return False

    # A connect under reset already holds the core; -hardRst would release
    # it into the boot ROM before the write.
    reset = [] if "mode=UR" in paths.profile.connect else ["-hardRst"]
    cmd = [paths.programmer, "-c", "port=swd", *paths.profile.connect, *reset,
           "-el", paths.extloader, "-w", file]
    if addr:
        cmd.append(addr)
    rc, out = shell.run(cmd, timeout=300)

    if "Download verified successfully" in out or "File download complete" in out:
        shell.ok(f"{label} -> {addr or 'address in file'}")
        return True
    shell.bad(f"{label}: programming failed",
              "flash controller wedged: UNPLUG and REPLUG USB; check the boot "
              "mode is dev boot" if "failed to erase" in out else None)
    for line in out.splitlines():
        if any(k in line for k in ("Error", "failed", "not found")):
            shell.note(line.strip())
    return False


def _flash(paths: Paths, entries, title: str) -> None:
    shell.head(title)
    if not require_dev_mode(paths):
        return

    if any(k == "signed_app" for _l, k, _a in entries):
        # Two guards, both refusing rather than warning - see image.py
        if not image.check_aligned(paths.signed_app,
                                   required=paths.profile.required_payload_offset):
            shell.bad("refusing to flash - the image would not boot")
            return
        if not image.check_fresh(paths):
            shell.bad("refusing to flash - you would not be flashing what you built")
            return

    all_ok = all(program(paths, _resolve(paths, key), addr, label)
                 for label, key, addr in entries)
    print()
    if all_ok:
        shell.ok("all regions verified")
        if paths.profile.name == "fer-dk":
            print("  NEXT: boot switch LEFT, power-cycle.")
        else:
            print("  NEXT: BOOT1 to flash boot (see UM3417 / silkscreen), power-cycle.")
    else:
        shell.bad("at least one region failed - do not expect the board to boot")


def cmd_flash(paths: Paths) -> None:
    if paths.profile.name != "fer-dk":
        regions = ", ".join(f"{label} @{addr}" for label, _k, addr in paths.profile.flash_map)
        _flash(paths, paths.profile.flash_map,
               f"{paths.profile.name} flash ({regions})")
        return
    _flash(paths, FLASH_MAP, "FULL four-region flash (app, weights, ecblob, FSBL)")


def cmd_flash_app(paths: Paths) -> None:
    if paths.profile.name != "fer-dk":
        # single-stage image: the app IS the FSBL, there is nothing to keep
        cmd_flash(paths)
        return
    shell.note("keeping the FSBL currently in flash")
    _flash(paths, [e for e in FLASH_MAP if e[0] != "FSBL"],
           "flash app + weights + ecblob (FSBL untouched)")


def cmd_flash_emotion(paths: Paths) -> None:
    shell.head("flash emotion weights @0x70400000")
    if _fer_only(paths, "flash-emotion") and require_dev_mode(paths):
        program(paths, _resolve(paths, "emotion_weights"), None,
                "emotion weights (address baked into the hex)")


def cmd_stock(paths: Paths) -> None:
    """ST's prebuilt image - the hardware/software bisect."""
    shell.head("flash ST's known-good prebuilt image")
    if not _fer_only(paths, "stock") or not require_dev_mode(paths):
        return
    shell.note("self-contained (FSBL + app + detector weights); leaves 0x70400000")
    if program(paths, _resolve(paths, "stock"), None, "ST prebuilt image"):
        print("  NEXT: switch LEFT + power-cycle. Face detection appearing means")
        print("        the BOARD is fine and any failure of our build is software.")


def cmd_check_image(paths: Paths, target: Path | None = None) -> None:
    shell.head("signed image alignment check")
    path = target or paths.signed_app
    need = paths.profile.required_payload_offset
    if image.check_aligned(path, required=need):
        image.check_fresh(paths)
    else:
        shell.note(f"payload MUST start at 0x{need:X}; 0x240 means the sign "
                   "command lacks -align")
