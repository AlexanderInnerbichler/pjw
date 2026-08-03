# PJW — "Please Just Work"

Build, flash and measurement tooling for an STM32N6 two-stage facial-emotion
pipeline. Every procedure in here is one that is known to work, with guards so
the failures already debugged cannot silently come back.

The reasoning behind those guards is in **[NOTES.md](NOTES.md)** — read it
before changing anything. Several of the failures are silent: the board does
nothing, with a valid header, verified flash content and a byte-identical
bootloader.

```
python tools/pjw.py doctor          # tools, config, board, artefacts
python tools/pjw.py sync            # repo -> model-zoo build copy
python tools/pjw.py build           # headless CubeIDE build + ecblob + sign
python tools/pjw.py flash-app       # app + weights + ecblob, keep the FSBL
python tools/pjw.py capture 30 -l "bright light"
python tools/pjw.py monitor         # live dashboard
python tools/pjw.py --help
```

## Configuration

Nothing is hardcoded to one machine. Paths resolve in this order:

1. `pjw.toml` at the repository root
2. `PJW_*` environment variables
3. discovery — globbing the usual install locations, newest match first

`pjw config` prints what it resolved **and where each answer came from**, so a
wrong path is visible rather than mysterious. `pjw config --example` prints a
template; there is also `pjw.toml.example`.

CubeIDE is discovered rather than pinned because it self-updates — the folder
still says `1.16.0` while the platform underneath is Eclipse 4.33.

## Layout

```
pjw/
  cli.py         subcommands and dispatch
  config.py      path discovery, pjw.toml
  shell.py       console output, subprocess
  doctor.py      health check
  image.py       signed-image guards (alignment, freshness, -align in configs)
  build.py       sync, build, sign, deploy, assets
  flash.py       flash variants, stock image, dev-mode checks
  capture.py     serial telemetry recording
  telemetry.py   THE row schema, parsing and statistics
  report.py      markdown + plots for one capture
  monitor.py     live Tk dashboard
  assets.py      PNG -> ARGB4444 reel sprites
  debug.py       core registers
tests/           runs without a board
```

## Tests

```
python -m pytest tools/tests -q
```

They need no hardware. They exist because every bug this tool has shipped was
mechanically detectable and shipped anyway:

- **columns matched by position** — inserting `ui_us` ahead of `loop_us` made
  every tool report the render time as the loop time. A capture was described
  as "29 ms loops, 33 fps" when the board was doing 71 ms and 14 fps.
- **schema drift** — the firmware header and the host's column list reached
  20 entries versus 13.
- **a dropped case** — a Makefile calls the signing tool as `$(SIGNER)`, and a
  lowercase-only match silently stopped checking both Makefiles for `-align`,
  the single most expensive bug in the project's history.

`test_telemetry.py` asserts the host schema still equals the header the
firmware actually prints, so those cannot drift again without a red test.

## Moving this to its own repository

It is already a package with a `pyproject.toml` and a console entry point:

```
pip install -e tools
pjw doctor
```

To split it out, move `tools/` to a new repository and set `modelzoo` and the
firmware root in `pjw.toml`. The only project-specific knowledge left in the
code is in `config.py` (`PROJECT`, `DEPLOY_CFG`, the flash map in `flash.py`)
and the column names in `telemetry.py` — those would become configuration.
