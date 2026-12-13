"""Getting source into the build copy and a signed image out of it.

The CubeIDE build stops at the ELF. Signing, and splitting the ecblob out of
it, are the model-zoo build machinery's post-build steps, so they run during a
full `deploy` but not during a plain `build`. Without them, flashing programs
whatever the last deploy signed - an image that is aligned, verifies, boots, and
does not contain the change just compiled. `build` therefore finishes the job
itself. See NOTES.md.
"""
from __future__ import annotations

import shutil
from pathlib import Path

from . import image, shell
from .config import DEPLOY_CFG, PROJECT, Paths

#: Files kept in the repo that the build copy needs.
#:
#: An incomplete list here fails as a LINK error in the model zoo, naming a
#: symbol that plainly exists in the source you are looking at - because the
#: build copy still has the old file. Anything edited in the firmware repo must
#: be listed.
SYNC_FILES = (
    Path("Application/STM32N6570-DK/Src/main.c"),
    Path("Application/STM32N6570-DK/Src/app_camerapipeline.c"),
    Path("Application/STM32N6570-DK/Inc/app_camerapipeline.h"),
    Path("Application/STM32N6570-DK/Inc/gt911_conf.h"),
    Path("Application/STM32N6570-DK/STM32CubeIDE/.project"),
    Path("Application/STM32N6570-DK/STM32CubeIDE/.cproject"),
)
SYNC_TREES = (
    Path("MiniSlotMachine"),
    Path("STM32Cube_FW_N6/Drivers/BSP/Components/gt911"),
)
MODEL_FILES = ("emotion.c", "emotion.h", "stai_emotion.c", "stai_emotion.h",
               "emotion_ecblobs.h", "emotion_data.xSPI2.bin", "emotion_data.hex")


def cmd_sync(paths: Paths, prune: bool = False) -> None:
    if paths.profile.is_cmake:
        shell.note(f"{paths.profile.name} builds in place - nothing to sync")
        return
    shell.head("sync source-of-record -> build copy")
    for rel in SYNC_FILES:
        src, dst = paths.firmware / rel, paths.buildcopy / rel
        if src.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            shell.ok(str(rel))
        else:
            shell.note(f"skip (absent): {rel}")

    for rel in SYNC_TREES:
        src, dst = paths.firmware / rel, paths.buildcopy / rel
        if not src.exists():
            continue
        if prune and dst.exists():
            # Deletions are not otherwise propagated, and a stale file left in
            # the build copy once survived a module being split in two.
            stale = {p.name for p in dst.rglob("*") if p.is_file()} - \
                    {p.name for p in src.rglob("*") if p.is_file()}
            for p in list(dst.rglob("*")):
                if p.is_file() and p.name in stale:
                    p.unlink()
                    shell.note(f"pruned {p.name}")
        shutil.copytree(src, dst, dirs_exist_ok=True)
        shell.ok(f"{rel}/")

    mdir = paths.firmware / "Model" / "STM32N6570-DK"
    for name in MODEL_FILES:
        if (mdir / name).exists():
            out = paths.buildcopy / "Model" / "STM32N6570-DK" / name
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(mdir / name, out)
    shell.ok("emotion network files")

    if not image.check_sign_configs(paths, verbose=False):
        shell.warn("build copy lost -align - repatching")
        image.fix_sign_configs(paths)
    if not prune:
        shell.note("deletions are NOT propagated - use `pjw sync --prune`")


def cmd_build(paths: Paths) -> None:
    if paths.profile.is_cmake:
        cmake_build(paths)
        return
    # Sync FIRST. CubeIDE builds the copy inside the model zoo, never the
    # source of record, so a build without this compiles the previous edit and
    # reports "0 errors, 0 warnings" for code that is not the code on disk.
    # That cost two flash cycles chasing a bug that had already been fixed.
    cmd_sync(paths)

    shell.head("headless CubeIDE build")
    if not shell.require(paths.cubeide, "STM32CubeIDE"):
        return
    if not image.check_sign_configs(paths, verbose=False):
        shell.warn("sign commands missing -align - patching before build")
        image.fix_sign_configs(paths)

    shell.note(f"using {paths.cubeide}")
    paths.workspace.mkdir(parents=True, exist_ok=True)
    _rc, out = shell.run([
        paths.cubeide, "--launcher.suppressErrors", "-nosplash",
        "-application", "org.eclipse.cdt.managedbuilder.core.headlessbuild",
        "-data", paths.workspace, "-import", paths.project_dir,
        "-cleanBuild", f"{PROJECT}/ModelZoo",
    ])
    # Warnings are surfaced, not just counted. The summary line reports "0
    # errors, 2 warnings" and the warnings themselves were being filtered out,
    # which makes a clean build indistinguishable from a nearly clean one.
    for line in out.splitlines():
        if any(k in line for k in ("Build Finished", "error:", "warning:",
                                   "undefined reference")):
            shell.note(line.strip())

    if not paths.elf.exists():
        shell.bad("no ELF produced")
        return
    shell.ok(f"ELF built ({paths.elf.stat().st_size / 1024:.1f} KB)")
    cmd_sign(paths)


def cmd_sign(paths: Paths) -> None:
    """The post-build steps the IDE does not do: ecblob split, then sign."""
    if paths.profile.is_cmake:
        cmake_sign(paths)
        return
    shell.head("post-build: ecblob + sign (-align)")
    if not paths.elf.exists():
        shell.bad("no ELF to sign", "run: pjw build")
        return
    if not (shell.require(paths.objcopy, "arm-none-eabi-objcopy")
            and shell.require(paths.signer, "STM32_SigningTool_CLI")):
        return

    noec = paths.out / f"{PROJECT}_noecblob.bin"
    steps = (
        ([paths.objcopy, "--dump-section",
          f".flash_section={paths.out / 'ecblob.bin'}", paths.elf],
         "ecblob extracted"),
        ([paths.objcopy, "-O", "binary", "--remove-section=.flash_section",
          paths.elf, noec], "raw binary without the ecblob"),
        # -align is NOT optional - see NOTES.md
        ([paths.signer, "-s", "-bin", noec, "-nk", "-t", "ssbl", "-hv", "2.3",
          "-align", "-o", paths.signed_app], "signed with -align"),
    )
    for cmd, label in steps:
        rc, out = shell.run(cmd, cwd=paths.project_dir)
        if rc != 0:
            tail = out.strip().splitlines()
            shell.bad(f"{label}: failed", tail[-1] if tail else None)
            return
        shell.ok(label)

    image.check_aligned(paths.signed_app)


def cmd_assets(paths: Paths, argv: list[str]) -> None:
    shell.head("reel artwork -> ARGB4444 C arrays")
    from . import assets
    assets.main(argv, repo=paths.repo)


def cmd_deploy(paths: Paths) -> None:
    """The model-zoo path: regenerate the network, build, and flash everything."""
    shell.head("model-zoo deploy (regenerate + build + COMPLETE flash)")
    if paths.profile.is_cmake:
        shell.bad(f"`deploy` is the model-zoo path; {paths.profile.name} uses "
                  "`pjw build` then `pjw flash`")
        return
    if not paths.venv_python.exists():
        shell.bad(f"venv missing: {paths.venv_python}")
        return
    from .flash import require_dev_mode
    if not require_dev_mode(paths):
        shell.note("the deploy auto-detects the serial number; with no board")
        shell.note("reachable it cannot flash properly")
        return
    if not image.check_sign_configs(paths, verbose=False):
        shell.warn("build copy missing -align - patching first")
        image.fix_sign_configs(paths)

    _rc, out = shell.run(
        [paths.venv_python, "stm32ai_main.py", "--config-path",
         "./config_file_examples/", "--config-name", DEPLOY_CFG],
        cwd=paths.modelzoo / "face_detection")
    for line in out.splitlines():
        if any(k in line for k in ("results ->", "deployment complete", "flashing",
                                   "Error", "error executing", "failed to erase")):
            shell.note(line.strip())
    print()
    if "deployment complete" in out:
        shell.ok("deploy reported completion")
        image.check_aligned(paths.signed_app)
        print("  NEXT: boot switch LEFT, power-cycle.")
    else:
        shell.bad("deploy did NOT complete - see the output above")
        if "failed to erase" in out:
            shell.note("flash controller wedged: UNPLUG and REPLUG the USB cable")


# --- CMake profiles --------------------------------------------------------
# No build copy, no IDE: the firmware directory is configured and built in
# place, so there is nothing to sync and nothing that can go stale between the
# source on disk and what gets compiled. CMake, Ninja and the GNU Arm toolchain
# are all open source, which is the point - only signing and programming stay
# with ST's tools, because the N6 boot ROM accepts nothing else.

def cmake_build(paths: Paths) -> None:
    shell.head(f"CMake build ({paths.profile.name})")
    tc = paths.toolchain_bin
    if not (shell.require(paths.cmake, "cmake", "uv sync --extra build")
            and shell.require(paths.ninja, "ninja", "uv sync --extra build")
            and shell.require(tc, "arm-none-eabi-gcc",
                              "put it on PATH, or install STM32CubeIDE")):
        return
    if not (paths.firmware / "CMakeLists.txt").exists():
        shell.bad(f"no CMakeLists.txt in {paths.firmware}",
                  "set `firmware` in pjw.toml")
        return

    out = paths.out
    if not (out / "build.ninja").exists():
        rc, log = shell.run([
            paths.cmake, "-S", paths.firmware, "-B", out, "-G", "Ninja",
            f"-DCMAKE_MAKE_PROGRAM={paths.ninja.as_posix()}",
            f"-DCMAKE_TOOLCHAIN_FILE={(paths.firmware / 'cmake' / 'arm-gcc.cmake').as_posix()}",
            f"-DARM_TOOLCHAIN_DIR={tc.as_posix()}",
            "-DCMAKE_BUILD_TYPE=Release",
        ])
        if rc != 0:
            _tail(log)
            shell.bad("cmake configure failed")
            return
        shell.ok("configured")

    rc, log = shell.run([paths.cmake, "--build", out])
    # warnings surfaced, not counted - same reasoning as the CubeIDE build
    for line in log.splitlines():
        if any(k in line for k in ("error:", "warning:", "undefined reference")):
            shell.note(line.strip())
    if rc != 0 or not paths.elf.exists():
        _tail(log)
        shell.bad("build failed - no ELF")
        return
    shell.ok(f"ELF built ({paths.elf.stat().st_size / 1024:.1f} KB)")
    cmake_sign(paths)


def cmake_sign(paths: Paths) -> None:
    shell.head("objcopy + sign (-align)")
    if not paths.elf or not paths.elf.exists():
        shell.bad("no ELF to sign", "run: pjw build")
        return
    if not (shell.require(paths.objcopy, "arm-none-eabi-objcopy")
            and shell.require(paths.signer, "STM32_SigningTool_CLI")):
        return
    raw = paths.out / f"{paths.profile.artifact}.bin"
    steps = (
        ([paths.objcopy, "-O", "binary", paths.elf, raw], "raw binary"),
        # -s: silent, otherwise the tool waits for a keypress on overwrite
        ([paths.signer, "-s", "-bin", raw, *paths.profile.sign_args,
          "-o", paths.signed_app], "signed with -align"),
    )
    for cmd, label in steps:
        rc, log = shell.run(cmd, cwd=paths.out)
        if rc != 0:
            _tail(log)
            shell.bad(f"{label}: failed")
            return
        shell.ok(label)
    image.check_aligned(paths.signed_app,
                        required=paths.profile.required_payload_offset)


def _tail(log: str, n: int = 15) -> None:
    for line in log.strip().splitlines()[-n:]:
        shell.note(line)
