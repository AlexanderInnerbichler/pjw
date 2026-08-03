# PJW — "Please Just Work"

Build, flash and measurement tooling for an STM32N6570-DK facial emotion
recognition pipeline.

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
| `monitor` | live dashboard, or `--replay <csv>` |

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
