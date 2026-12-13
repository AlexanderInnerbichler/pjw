"""Guards on the signed application image.

Two failures live here, both of which cost real days and both of which are
silent - the board simply does nothing, with a valid header, verified flash
content and a byte-identical bootloader.

  1. A payload that is not aligned to 0x400. The FSBL reads the vector table
     from there; without `-align` the signing tool puts it at 0x240 and the
     application never executes an instruction. ST's own Makefile omits the
     flag. See NOTES.md.

  2. An image older than the ELF beside it. The CubeIDE build stops at the ELF,
     so building and then flashing programs whatever the last *deploy* signed -
     an image that is correctly aligned, verifies, boots, and does not contain
     the change just compiled.

Both are checked before every flash, and both refuse rather than warn.
"""
from __future__ import annotations

import re
from pathlib import Path

from . import profiles, shell
from .config import REQUIRED_PAYLOAD_OFFSET, Paths

#: files whose sign command must carry -align
SIGN_CONFIGS = (
    Path("Application/STM32N6570-DK/Makefile"),
    Path("Application/NUCLEO-N657X0-Q/Makefile"),
    Path("stmaic_STM32N6570-DK.conf"),
    Path("stmaic_NUCLEO-N657X0-Q.conf"),
)


def payload_offset(path: Path) -> int | None:
    """Offset of the vector table: first place two consecutive 0x34xxxxxx words appear.

    The initial stack pointer and reset vector both live in AXISRAM, so a pair
    of words with that top byte is the payload start."""
    data = Path(path).read_bytes()

    def word(o: int) -> int:
        return int.from_bytes(data[o:o + 4], "little") if o + 4 <= len(data) else 0

    for off in range(0, min(0x1000, len(data) - 8), 4):
        if (word(off) >> 24) == 0x34 and (word(off + 4) >> 24) == 0x34:
            return off
    return None


def check_aligned(path: Path, verbose: bool = True,
                  required: int = REQUIRED_PAYLOAD_OFFSET) -> bool:
    """`required` comes from the profile; every known N6 image needs 0x400."""
    if path is None or not Path(path).exists():
        if verbose:
            shell.bad(f"image missing: {path}", "run: pjw build")
        return False

    off = payload_offset(path)
    if off is None:
        if verbose:
            shell.bad(f"{path.name}: no vector table - is this a signed image?")
        return False
    if off != required:
        if verbose:
            shell.bad(
                f"{path.name}: payload @0x{off:X}, must be 0x{required:X} - will NOT boot",
                "the sign command is missing -align; run: pjw doctor --fix")
        return False

    if verbose:
        data = Path(path).read_bytes()
        sp = int.from_bytes(data[off:off + 4], "little")
        pc = int.from_bytes(data[off + 4:off + 8], "little")
        shell.ok(f"{path.name}: payload @0x{off:X} (SP=0x{sp:08X} PC=0x{pc:08X})")
    return True


def check_fresh(paths: Paths, verbose: bool = True) -> bool:
    """True if the signed image is no older than the ELF it should come from."""
    elf, sbin = paths.elf, paths.signed_app
    if not elf or not sbin:
        return True                       # nothing built here; doctor reports it
    if not elf.exists() or not sbin.exists():
        return True                       # check_aligned already reports the gap
    age = elf.stat().st_mtime - sbin.stat().st_mtime
    if age <= 1.0:
        return True
    if verbose:
        shell.bad(f"{sbin.name} is {age / 60:.0f} min OLDER than the ELF",
                  "run: pjw sign")
    return False


_SIGN_RE = re.compile(r"(ssbl.*?-hv\s*2\.3)", re.IGNORECASE)


#: A Makefile calls the tool through a variable - `$(SIGNER)` - so the match has
#: to be case-insensitive. Missing that silently skipped both Makefiles.
def _is_sign_line(line: str) -> bool:
    low = line.lower()
    return "ssbl" in low and "-hv" in low and "signer" in low.replace("signingtool", "signer")


def _sign_lines(text: str) -> list[str]:
    return [ln for ln in text.splitlines() if _is_sign_line(ln)]


def check_sign_configs(paths: Paths, verbose: bool = True) -> bool:
    """Every sign command in the build copy must pass -align.

    A CMake profile signs from pjw itself, so its one sign command is the
    profile's argument list, and that is what gets checked."""
    # getattr: callers may pass any object with the old Paths attributes
    prof = getattr(paths, "profile", profiles.FER_DK)
    if prof.is_cmake:
        ok = "-align" in prof.sign_args
        if verbose:
            if ok:
                shell.ok(f"profile {prof.name}: sign args carry -align")
            else:
                shell.bad(f"profile {prof.name}: sign args WITHOUT -align",
                          "add -align to sign_args in pjw/profiles.py")
        return ok
    if not paths.buildcopy:
        if verbose:
            shell.bad("no model-zoo build copy - cannot check sign commands",
                      "set `modelzoo` in pjw.toml")
        return False
    all_ok = True
    for rel in SIGN_CONFIGS:
        f = paths.buildcopy / rel
        if not f.exists():
            continue
        cmds = _sign_lines(f.read_text(errors="replace"))
        missing = [c for c in cmds if "-align" not in c]
        if missing:
            all_ok = False
            if verbose:
                shell.bad(f"{rel.as_posix()}: sign command WITHOUT -align",
                          "run: pjw doctor --fix")
        elif verbose and cmds:
            shell.ok(f"{rel.as_posix()}: sign command has -align ({len(cmds)} cmd)")
    return all_ok


def fix_sign_configs(paths: Paths) -> int:
    """Insert -align into every sign command that lacks it. Returns count."""
    fixed = 0
    if not paths.buildcopy:
        return 0
    for rel in SIGN_CONFIGS:
        f = paths.buildcopy / rel
        if not f.exists():
            continue
        text = f.read_text(errors="replace")
        out = []
        for ln in text.splitlines(keepends=True):
            if ln.strip() and _is_sign_line(ln) and "-align" not in ln:
                ln = _SIGN_RE.sub(r"\1 -align", ln, count=1)
                fixed += 1
            out.append(ln)
        if fixed:
            f.write_text("".join(out))
    return fixed
