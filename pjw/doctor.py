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
                     ("ecblob", paths.out / "ecblob.bin")):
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
    if image.check_aligned(paths.signed_app) and image.check_fresh(paths):
        shell.ok("signed image is not older than the ELF")

    _board(paths)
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
    for key in ("modelzoo", "cubeide", "programmer", "signer"):
        shell.note(f"{key:<11} {getattr(paths, key)}   [{paths.source.get(key)}]")
    shell.note(f"{'workspace':<11} {paths.workspace}")
    shell.note(f"{'repo':<11} {paths.repo}   [{paths.source.get('repo', '')}]")
    shell.note(f"{'firmware':<11} {paths.firmware}   [{paths.source.get('firmware', '')}]")
    print()
    shell.note(f"override any of these in {CONFIG_NAME}; "
               f"`pjw config --example` prints a template")
