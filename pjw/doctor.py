"""Health check: tools, configuration, board, sync state, artefacts.

Run this when anything feels wrong. It reports where each path came from, so a
wrong answer is visible rather than mysterious, and it never stops at the first
failure - a missing signing tool should not hide the fact that the board is
also unplugged.
"""
from __future__ import annotations

from . import flash, image, shell
from .config import CONFIG_NAME, Paths, example_toml


def _tools(paths: Paths) -> None:
    if paths.profile.is_cmake:
        _tools_cmake(paths)
        return
    shell.head("tools")
    for key, label in (("cubeide", "STM32CubeIDE"),
                       ("programmer", "STM32_Programmer_CLI"),
                       ("signer", "STM32_SigningTool_CLI"),
                       ("modelzoo", "stm32ai-modelzoo-services")):
        p = getattr(paths, key)
        src = paths.source.get(key, "?")
        if p and p.exists():
            shell.ok(f"{label:<26} {p}")
            shell.note(f"{'':<26} found via {src}")
        else:
            shell.bad(f"{label} not found (searched: {src})",
                      f"add it to {CONFIG_NAME} - see `pjw config --example`")

    for label, p in (("objcopy", paths.objcopy), ("gdb", paths.gdb),
                     ("gdbserver", paths.gdbserver),
                     ("external loader", paths.extloader)):
        if p and p.exists():
            shell.ok(f"{label:<26} {p.name}")
        else:
            shell.warn(f"{label} not found")

    if paths.venv_python.exists():
        shell.ok(f"{'model-zoo venv':<26} {paths.venv_python}")
    else:
        shell.warn("model-zoo venv missing (needed for deploy and assets)")


def _tools_cmake(paths: Paths) -> None:
    """A CMake profile needs no IDE and no model zoo - only these."""
    shell.head(f"tools ({paths.profile.name})")
    gcc = paths.toolchain_bin
    required = (
        ("cmake", paths.cmake, "uv sync --extra build"),
        ("ninja", paths.ninja, "uv sync --extra build"),
        ("arm-none-eabi-gcc", gcc, "put it on PATH, or install STM32CubeIDE"),
        ("arm-none-eabi-objcopy", paths.objcopy, None),
        ("STM32_SigningTool_CLI", paths.signer, None),
        ("STM32_Programmer_CLI", paths.programmer, None),
        ("external loader", paths.extloader, "install STM32CubeProgrammer"),
    )
    for label, p, fix in required:
        if p and p.exists():
            shell.ok(f"{label:<26} {p}")
        else:
            shell.bad(f"{label} not found",
                      fix or f"add it to {CONFIG_NAME} - see `pjw config --example`")
    if paths.extloader and paths.extloader.exists():
        shell.note(f"{'':<26} every write passes -el {paths.extloader.name}")


def _probe(paths: Paths) -> None:
    """Which board is on the ST-LINK. Works in every boot mode, because it asks
    the probe, not the core - so it distinguishes "wrong board" from "flash boot"."""
    if not paths.programmer:
        return
    _rc, out = shell.run([paths.programmer, "-l", "st-link"], timeout=30)
    boards = [ln.split(":", 1)[1].strip() for ln in out.splitlines()
              if "Board Name" in ln]
    if not boards:
        shell.warn("no ST-LINK probe found - is the USB cable plugged in?")
    elif paths.profile.board in boards:
        shell.ok(f"probe sees {paths.profile.board}")
    else:
        shell.bad(f"probe sees {', '.join(boards)}, profile "
                  f"{paths.profile.name} expects {paths.profile.board}",
                  "plug in the right board, or set [project] profile in pjw.toml")


def _board(paths: Paths) -> None:
    shell.head("board")
    out = flash.dev_mode(paths)
    if out:
        shell.ok("core reachable => DEV MODE")
        for line in out.splitlines():
            if "Board Name" in line or "Device ID" in line:
                shell.note(line.strip())
    else:
        shell.warn("no core - either boot-from-flash (normal) or unplugged")


def _sync(paths: Paths) -> None:
    from .build import SYNC_FILES

    shell.head("source of record vs build copy")
    for rel in SYNC_FILES:
        a, b = paths.firmware / rel, paths.buildcopy / rel
        if not a.exists():
            continue
        if not b.exists():
            shell.bad(f"{rel.name} missing in the build copy", "run: pjw sync")
        elif a.read_bytes() != b.read_bytes():
            shell.bad(f"{rel.name} DIFFERS from the build copy", "run: pjw sync")
        else:
            shell.ok(f"{rel.name} in sync")


def _artifacts(paths: Paths) -> None:
    shell.head("build artefacts")
    for label, p in (("signed app", paths.signed_app),
                     ("ELF", paths.elf),
                     ("ecblob", None if paths.profile.is_cmake
                      else paths.out / "ecblob.bin")):
        if p is None:
            continue
        if p.exists():
            shell.ok(f"{label:<12} {p.stat().st_size / 1024:8.1f} KB  {p.name}")
        else:
            shell.warn(f"{label} missing")


def run(paths: Paths, fix: bool = False) -> None:
    shell.reset()
    _tools(paths)

    shell.head("sign configuration (-align)  <-- the big one")
    if fix:
        n = image.fix_sign_configs(paths)
        shell.note(f"patched {n} sign command(s)" if n else "nothing to patch")
    if image.check_sign_configs(paths):
        shell.ok("all sign commands carry -align")

    shell.head("built image")
    if (image.check_aligned(paths.signed_app,
                            required=paths.profile.required_payload_offset)
            and image.check_fresh(paths)):
        shell.ok("signed image is not older than the ELF")

    _board(paths)
    _probe(paths)
    if not paths.profile.is_cmake:
        _sync(paths)
    _artifacts(paths)

    shell.head("summary")
    if shell.problems:
        for p in shell.problems:
            shell.bad(p)
    else:
        shell.ok("everything checks out")


def show_config(paths: Paths, example: bool = False) -> None:
    if example:
        print(example_toml())
        return
    shell.head("resolved paths")
    shell.note(f"{'profile':<11} {paths.profile.name} ({paths.profile.board})   "
               f"[{paths.source.get('profile', '')}]")
    keys = (("cmake", "ninja", "cubeide", "programmer", "signer")
            if paths.profile.is_cmake
            else ("modelzoo", "cubeide", "programmer", "signer"))
    for key in keys:
        shell.note(f"{key:<11} {getattr(paths, key)}   [{paths.source.get(key)}]")
    shell.note(f"{'workspace':<11} {paths.workspace}")
    shell.note(f"{'repo':<11} {paths.repo}   [{paths.source.get('repo', '')}]")
    shell.note(f"{'firmware':<11} {paths.firmware}   [{paths.source.get('firmware', '')}]")
    print()
    shell.note(f"override any of these in {CONFIG_NAME}; "
               f"`pjw config --example` prints a template")
