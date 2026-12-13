"""Where everything lives.

Every path the tool needs is resolved here, in this order:

    1. an explicit entry in pjw.toml
    2. the PJW_* environment variable
    3. discovery - globbing the usual install locations, newest first

Nothing is hardcoded to one machine. The previous version pinned five absolute
paths into the source, which meant the tool ran on exactly one laptop; for a
project whose whole point is that someone else can reproduce it, that was the
most exposed weakness in the repository.

`pjw doctor` prints what it resolved and where each answer came from, so a
wrong path is visible rather than mysterious.
"""
from __future__ import annotations

import os
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path

from . import profiles
from .profiles import Profile

try:                                     # 3.11+; the venv is 3.12
    import tomllib
except ModuleNotFoundError:              # pragma: no cover
    tomllib = None

#: The root of THIS checkout - where pjw.toml is looked for first.
#:
#: parents[1], not [2]. It was [2] while the package lived at
#: bachelor_firmware/tools/pjw/, where two levels up was the firmware repo.
#: Standalone the layout is pjw/pjw/config.py, so two levels up is whatever
#: directory the checkout happens to sit in - the desktop, here. The effect was
#: silent: run from anywhere except the checkout, pjw.toml was not found, `repo`
#: fell back to that parent, and captures were written to <desktop>/docs/data
#: with no commit in their provenance because it is not a git repository.
REPO = Path(__file__).resolve().parents[1]
CONFIG_NAME = "pjw.toml"

#: Where each tool is normally installed. Globs, newest match wins.
_SEARCH = {
    "cubeide": [
        r"C:\ST\STM32CubeIDE*\STM32CubeIDE\stm32cubeide.exe",
        r"C:\Program Files\STMicroelectronics\STM32CubeIDE*\STM32CubeIDE\stm32cubeide.exe",
        "/opt/st/stm32cubeide*/stm32cubeide",
    ],
    "programmer": [
        r"C:\Program Files\STMicroelectronics\STM32Cube\STM32CubeProgrammer\bin\STM32_Programmer_CLI.exe",
        r"C:\Program Files (x86)\STMicroelectronics\STM32Cube\STM32CubeProgrammer\bin\STM32_Programmer_CLI.exe",
        "/opt/stm32cubeprog/bin/STM32_Programmer_CLI",
    ],
    "signer": [
        r"C:\Program Files\STMicroelectronics\STM32Cube\STM32CubeProgrammer\bin\STM32_SigningTool_CLI.exe",
        "/opt/stm32cubeprog/bin/STM32_SigningTool_CLI",
    ],
    # cmake and ninja come from PyPI (`uv sync --extra build`), so they sit
    # next to the interpreter running pjw rather than anywhere global.
    "cmake": [str(Path(sys.executable).parent / "cmake*")],
    "ninja": [str(Path(sys.executable).parent / "ninja*")],
    "modelzoo": [
        str(Path.home() / "Desktop" / "stm32ai-modelzoo-services"),
        str(Path.home() / "stm32ai-modelzoo-services"),
        str(REPO.parent / "stm32ai-modelzoo-services"),
    ],
}

# Defaults of the original project. The board-specific facts now live in
# profiles.py; these names stay because the fer-dk code paths use them.
PROJECT = profiles.FER_DK.artifact
DEPLOY_CFG = "deployment_fd_n6_blazeface.yaml"
EXTLOADER_NAME = profiles.FER_DK.extloader
REQUIRED_PAYLOAD_OFFSET = profiles.FER_DK.required_payload_offset   # NOTES.md, -align


def _newest(patterns: list[str]) -> Path | None:
    """Newest match across the patterns - never pin a version number.

    CubeIDE self-updates (the folder still says 1.16.0 while the platform is
    Eclipse 4.33), so globbing and taking the newest is the only thing that
    keeps working across updates."""
    hits: list[Path] = []
    for pat in patterns:
        p = Path(pat)
        if any(ch in pat for ch in "*?"):
            anchor = p.anchor or "."
            rel = str(p.relative_to(p.anchor)) if p.anchor else pat
            hits += list(Path(anchor).glob(rel))
        elif p.exists():
            hits.append(p)
    return sorted(hits, reverse=True)[0] if hits else None


@dataclass
class Paths:
    """Resolved locations, with a note on how each was found."""

    repo: Path
    firmware: Path
    modelzoo: Path | None
    cubeide: Path | None
    programmer: Path | None
    signer: Path | None
    workspace: Path
    source: dict[str, str] = field(default_factory=dict)
    profile: Profile = profiles.FER_DK
    cmake: Path | None = None
    ninja: Path | None = None

    # --- derived: the model-zoo build copy ---------------------------------
    # All None when the model zoo was not found. It usually is found, which is
    # why these were unguarded and raised `None / str` on the first machine
    # without it - including CI. Building and flashing genuinely cannot work
    # without it, and `doctor` says so; everything else, the monitor included,
    # must still run.
    @property
    def buildcopy(self) -> Path | None:
        if self.profile.is_cmake or not self.modelzoo:
            return None
        return self.modelzoo / "application_code" / "face_detection" / "STM32N6"

    @property
    def project_dir(self) -> Path | None:
        bc = self.buildcopy
        return bc / "Application" / "STM32N6570-DK" / "STM32CubeIDE" if bc else None

    @property
    def out(self) -> Path | None:
        if self.profile.is_cmake:
            # built in place, no copy - the source of record IS the build input
            return self.firmware / "build"
        pd = self.project_dir
        return pd / "ModelZoo" if pd else None

    @property
    def signed_app(self) -> Path | None:
        return self.out / f"{self.profile.artifact}_signed.bin" if self.out else None

    @property
    def elf(self) -> Path | None:
        return self.out / f"{self.profile.artifact}.elf" if self.out else None

    @property
    def venv_python(self) -> Path | None:
        return self.modelzoo / ".venv" / "Scripts" / "python.exe" if self.modelzoo else None

    @property
    def extloader(self) -> Path | None:
        if not self.programmer:
            return None
        return self.programmer.parent / "ExternalLoader" / self.profile.extloader

    @property
    def toolchain_bin(self) -> Path | None:
        """Directory holding arm-none-eabi-gcc: PATH first, then CubeIDE's copy.

        CubeIDE bundles a plain GNU Arm toolchain, so the compiler stays open
        source even when it is found inside a proprietary IDE's folder."""
        gcc = shutil.which("arm-none-eabi-gcc")
        if gcc:
            return Path(gcc).parent
        exe = _plugin(self.cubeide, "*gnu-tools-for-stm32*",
                      Path("tools") / "bin" / "arm-none-eabi-gcc.exe")
        return exe.parent if exe else None

    @property
    def objcopy(self) -> Path | None:
        if self.profile.is_cmake and self.toolchain_bin:
            for name in ("arm-none-eabi-objcopy.exe", "arm-none-eabi-objcopy"):
                if (self.toolchain_bin / name).exists():
                    return self.toolchain_bin / name
        return _plugin(self.cubeide, "*gnu-tools-for-stm32*",
                       Path("tools") / "bin" / "arm-none-eabi-objcopy.exe")

    @property
    def gdb(self) -> Path | None:
        return _plugin(self.cubeide, "*gnu-tools-for-stm32*",
                       Path("tools") / "bin" / "arm-none-eabi-gdb.exe")

    @property
    def gdbserver(self) -> Path | None:
        return _plugin(self.cubeide, "*stlink-gdb-server*",
                       Path("tools") / "bin" / "ST-LINK_gdbserver.exe")

    @property
    def data(self) -> Path:
        return self.repo / "docs" / "data"


def _plugin(cubeide: Path | None, pattern: str, rel: Path) -> Path | None:
    """An executable inside a CubeIDE plugin directory, newest plugin first."""
    if not cubeide:
        return None
    for d in sorted((cubeide.parent / "plugins").glob(pattern), reverse=True):
        exe = d / rel
        if exe.exists():
            return exe
    return None


def _load_toml(repo: Path | None) -> dict:
    """The [paths] table of the first pjw.toml found."""
    return _load_toml_doc(repo).get("paths", {})


def _load_toml_doc(repo: Path | None) -> dict:
    """The first pjw.toml found: beside the driven project, or beside the tool.

    Both places matter now that this can be its own repository. In the firmware
    checkout the config sits at the root; installed separately, it sits next to
    the package and names the firmware it drives. As a submodule at
    <project>/tools/pjw, the project's own pjw.toml two levels up wins over
    anything beside the tool.

    The directory the file was found in is returned as "_dir", so relative
    paths inside it mean the same thing from whatever directory pjw runs in."""
    superproject = REPO.parents[1] if REPO.parent.name == "tools" else None
    roots = [r for r in (repo, superproject, REPO, Path.cwd()) if r]
    for root in roots:
        for candidate in (root / CONFIG_NAME, root / "tools" / CONFIG_NAME):
            if candidate.exists() and tomllib:
                with candidate.open("rb") as f:
                    doc = tomllib.load(f)
                doc["_dir"] = candidate.parent
                return doc
    return {}


def load(repo: Path | None = None) -> Paths:
    doc = _load_toml_doc(repo)
    toml = doc.get("paths", {})
    source: dict[str, str] = {}

    pname = doc.get("project", {}).get("profile") or os.environ.get("PJW_PROFILE")
    profile = profiles.get(pname)
    source["profile"] = (CONFIG_NAME if doc.get("project", {}).get("profile")
                         else "$PJW_PROFILE" if pname else "default")

    # The project being driven, which is NOT where this code lives once the
    # tool has its own repository. Guessing it from __file__ put `repo` at the
    # desktop, and firmware/ nowhere at all.
    if repo is None:
        if toml.get("repo"):
            repo = Path(toml["repo"]).expanduser()
            if not repo.is_absolute():
                repo = (doc["_dir"] / repo).resolve()
            source["repo"] = CONFIG_NAME
        elif os.environ.get("PJW_REPO"):
            repo = Path(os.environ["PJW_REPO"]).expanduser()
            source["repo"] = "$PJW_REPO"
        else:
            repo = REPO
            source["repo"] = "this checkout"
    else:
        repo = Path(repo).resolve()       # `--repo .` must survive a cwd change
        source["repo"] = "argument"

    if toml.get("firmware"):
        firmware = Path(toml["firmware"]).expanduser()
        if not firmware.is_absolute():
            firmware = repo / firmware
        source["firmware"] = CONFIG_NAME
    elif os.environ.get("PJW_FIRMWARE"):
        firmware = Path(os.environ["PJW_FIRMWARE"]).expanduser()
        source["firmware"] = "$PJW_FIRMWARE"
    else:
        firmware = repo / ("firmware" if profile.is_cmake
                           else Path("firmware") / "STM32N6-FaceDetection")
        source["firmware"] = "under repo"

    def resolve(key: str, env: str) -> Path | None:
        if key in toml:
            source[key] = f"{CONFIG_NAME}"
            return Path(toml[key]).expanduser()
        if os.environ.get(env):
            source[key] = f"${env}"
            return Path(os.environ[env]).expanduser()
        found = _newest(_SEARCH.get(key, []))
        if found is None and key in ("programmer", "signer", "cubeide",
                                     "cmake", "ninja"):
            which = shutil.which(Path(_SEARCH[key][0]).name.rstrip("*"))
            if which:
                source[key] = "PATH"
                return Path(which)
        source[key] = "discovered" if found else "NOT FOUND"
        return found

    ws = toml.get("workspace") or os.environ.get("PJW_WORKSPACE")
    return Paths(
        repo=repo,
        firmware=firmware,
        modelzoo=resolve("modelzoo", "PJW_MODELZOO"),
        cubeide=resolve("cubeide", "PJW_CUBEIDE"),
        programmer=resolve("programmer", "PJW_PROGRAMMER"),
        signer=resolve("signer", "PJW_SIGNER"),
        # a build workspace is scratch; keep it short, Windows path limits bite
        workspace=Path(ws).expanduser() if ws else Path(
            os.environ.get("TEMP", "/tmp")) / "pjw_ws",
        source=source,
        profile=profile,
        cmake=resolve("cmake", "PJW_CMAKE") if profile.is_cmake else None,
        ninja=resolve("ninja", "PJW_NINJA") if profile.is_cmake else None,
    )


def example_toml() -> str:
    return (
        "# Drop this next to the repository root as pjw.toml to override\n"
        "# anything the tool cannot discover on your machine.\n"
        "[project]\n"
        '# profile = "fer-dk"        # or "iot-nucleo" - see pjw/profiles.py\n'
        "\n"
        "[paths]\n"
        '# modelzoo   = "D:/work/stm32ai-modelzoo-services"\n'
        '# cubeide    = "D:/ST/STM32CubeIDE/stm32cubeide.exe"\n'
        '# programmer = "D:/ST/Programmer/bin/STM32_Programmer_CLI.exe"\n'
        '# signer     = "D:/ST/Programmer/bin/STM32_SigningTool_CLI.exe"\n'
        '# workspace  = "C:/m/ws_pjw"\n'
    )


if __name__ == "__main__":          # pragma: no cover - manual check
    p = load()
    for k in ("modelzoo", "cubeide", "programmer", "signer"):
        print(f"{k:11} {getattr(p, k)}   [{p.source.get(k)}]")
    sys.exit(0)
