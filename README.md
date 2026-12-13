# PJW — "Please Just Work"

Build, flash and measurement tooling for STM32N6 projects, with guards that
refuse rather than warn on known silent failures. Two project profiles: the
STM32N6570-DK facial-emotion pipeline and a low-power MQTT sensor on the
NUCLEO-N657X0-Q.

```bash
uv sync --all-extras
uv run pjw doctor      # tools, config, board, artefacts
uv run pjw monitor     # live dashboard
uv run pjw --help
```

Copy `pjw.toml.example` to `pjw.toml` and point `repo` at the firmware.
`pjw config` shows every path it resolved and where each answer came from.

## Commands

| | |
|---|---|
| `doctor` | health check; `--fix` repairs sign commands missing `-align` |
| `sync` `build` `sign` | source → build copy → headless CubeIDE build → signed image |
| `flash` `flash-app` | program the board, with or without the FSBL |
| `capture [s]` | record telemetry; `--follow` to just watch |
| `analyse <csv>` | markdown + figures for a capture |
| `monitor` | live dashboard, or `--replay <csv>` (fer-dk) |
| `ram-run [elf]` | load an ELF into RAM and start it: no flash write, no jumper change (iot-nucleo, dev boot) |

## Profiles

The board-specific facts live in `pjw/profiles.py`, one dataclass per
project; every guard applies to both. Choose one in `pjw.toml`:

```toml
[project]
profile = "iot-nucleo"      # default: "fer-dk"
```

| | `fer-dk` (default) | `iot-nucleo` |
|---|---|---|
| Board | STM32N6570-DK | NUCLEO-N657X0-Q |
| Build | headless CubeIDE in the model-zoo build copy | CMake + Ninja + arm-none-eabi-gcc, in place (`uv sync --extra build`) |
| Image | signed app @0x70100000 + weights + FSBL | one FSBL/LRUN image @0x70000000 (`-t fsbl -of 0x80000000 -hv 2.3 -align`) |
| External loader | `MX66UW1G45G_STM32N6570-DK` | `MX25UM51245G_STM32N6570-NUCLEO` |
| SWD connect | hotplug | under reset (hotplug never finds the core) |
| Before every write | board name on the ST-LINK | board name, and the boot pins read from `SYSCFG_BOOTSR` (refuses unless dev boot) |
| Telemetry | per-frame emotion CSV | per-cycle CSV (`pjw/iot_telemetry.py`), `analyse` writes a phase/delivery report |

As a submodule at `<project>/tools/pjw`, the project's own `pjw.toml` two
levels up is found first, and relative paths in it are relative to the file.
The Nucleo's failure modes are in `NOTES.md` section 8.

## Monitor

Tabs: Live, Emotion, Confusion, Spins, Timing, Library, Compare, with a
scrubbable timeline. Three modes — **live** (port held), **offline** (port
released, rows kept), **file** (a loaded capture).

## Layout

```
pjw/
  cli config shell doctor      command line, paths, health
  build flash image            build and program, with guards
  capture telemetry provenance record, parse, trace to a firmware build
  report assets debug          figures, sprites, registers
  monitor/                     the dashboard
tests/                         85 tests, no board or display needed
```

Two guards refuse rather than warn, and both exist because the failure is
silent: the signed payload must start at `0x400`, and the image must not be
older than the ELF beside it. **[NOTES.md](NOTES.md)** has the reasoning — read
it before changing `image.py` or `build.py`.

## Licence

MIT. Contains no STMicroelectronics code: ST's CLI tools are invoked as
separate processes and discovered where you installed them. The firmware is a
separate repository under ST's own terms (SLA0044, BSD-3-Clause, Apache-2.0).

STM32 is a trademark of STMicroelectronics; this project is not affiliated with
or endorsed by ST.
