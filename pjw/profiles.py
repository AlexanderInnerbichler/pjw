"""Project profiles: which board, which image, which flash map.

pjw started life driving exactly one project (the face-emotion demo on the
STM32N6570-DK), and everything board-specific was a module constant. A second
project - a low-power MQTT sensor on the NUCLEO-N657X0-Q - needs a different
external loader, a different image layout and a different build, but every
guard in NOTES.md applies to it unchanged. So the board-specific facts live
here, one dataclass per project, and the guards stay where they are.

Selected in pjw.toml:

    [project]
    profile = "iot-nucleo"      # default: "fer-dk"

The default reproduces the old behaviour exactly; nothing that worked before
has to say which profile it is.
"""
from __future__ import annotations

from dataclasses import dataclass

#: label, resolver key, address (None = address baked into the file)
FlashEntry = tuple[str, str, "str | None"]


@dataclass(frozen=True)
class Profile:
    name: str
    board: str                         # as STM32_Programmer_CLI reports it
    extloader: str                     # file name under ExternalLoader/
    build: str                         # "cubeide-modelzoo" | "cmake"
    artifact: str                      # stem of the ELF and the signed image
    flash_map: tuple[FlashEntry, ...]
    #: arguments to STM32_SigningTool_CLI between `-bin <in>` and `-o <out>`.
    #: Must carry -align - see NOTES.md section 1.
    sign_args: tuple[str, ...]
    required_payload_offset: int = 0x400
    #: first column of the firmware's CSV header; identifies header lines
    telemetry_key: str = "frame"
    #: STM32_Programmer_CLI connect arguments after `-c port=swd`
    connect: tuple[str, ...] = ("mode=HOTPLUG",)
    #: how to put this board into development boot - printed when it is not
    dev_boot_hint: str = "boot switch RIGHT (dev mode), then UNPLUG and REPLUG USB"
    #: address of a register holding the latched boot pins, read before any
    #: write when the connect mode cannot tell the boot mode (None: not used)
    boot_status_reg: int | None = None
    #: vector table of an image linked to run from RAM, for `pjw ram-run`
    ram_vector_table: int | None = None

    @property
    def is_cmake(self) -> bool:
        return self.build == "cmake"


FER_DK = Profile(
    name="fer-dk",
    board="STM32N6570-DK",
    extloader="MX66UW1G45G_STM32N6570-DK.stldr",
    build="cubeide-modelzoo",
    artifact="STM32N6570-DK_GettingStarted_FaceDetection",
    flash_map=(
        ("signed app",       "signed_app",       "0x70100000"),
        ("detector weights", "detector_weights", "0x70380000"),
        ("ecblob",           "ecblob",           "0x71380000"),
        ("FSBL",             "fsbl",             None),
    ),
    sign_args=("-nk", "-t", "ssbl", "-hv", "2.3", "-align"),
)

#: Single-stage image: the whole application runs in the FSBL slot and the
#: boot ROM copies it into AXISRAM ("LRUN"). Sign arguments are those of ST's
#: Nucleo NetXDuo examples (readme of Nx_UDP_Echo_Client, CubeN6 1.3.0), plus
#: -align, which that readme says is required from CubeProgrammer 2.21 on.
IOT_NUCLEO = Profile(
    name="iot-nucleo",
    board="NUCLEO-N657X0-Q",
    extloader="MX25UM51245G_STM32N6570-NUCLEO.stldr",
    build="cmake",
    artifact="iot_sensor",
    flash_map=(("signed image", "signed_app", "0x70000000"),),
    sign_args=("-nk", "-of", "0x80000000", "-t", "fsbl", "-hv", "2.3", "-align"),
    telemetry_key="cycle",
    # HOTPLUG never finds the core on this board ("Unable to get core ID"),
    # in either boot mode; connecting under hardware reset does (measured
    # 13.12.2026, ST-LINK V3J15M6, CubeProgrammer 2.22.0).
    connect=("mode=UR", "reset=HWrst"),
    dev_boot_hint="JP1 (BOOT0) at 0, JP2 (BOOT1) at 1 - dev boot, see UM3417 - then UNPLUG and REPLUG USB",
    boot_status_reg=0x56008100,     # SYSCFG_BOOTSR, RM0486
    ram_vector_table=0x34180400,    # AXISRAM2, the FSBL load address
)

PROFILES = {p.name: p for p in (FER_DK, IOT_NUCLEO)}
DEFAULT = FER_DK.name


def get(name: str | None) -> Profile:
    if not name:
        return PROFILES[DEFAULT]
    try:
        return PROFILES[name]
    except KeyError:
        raise ValueError(f"unknown profile {name!r}; "
                         f"known: {', '.join(PROFILES)}") from None
