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
  assets.py      PNG -> ARGB4444 reel sprites
  debug.py       core registers
  monitor/       live dashboard (see below)
tests/           runs without a board
```

## Monitor

```
python tools/pjw.py monitor [--port COMx] [--replay docs/data/some.csv]
```

A pinned header and footer with tabs between them: **Live · Emotion · Timing ·
Library · Compare**.

```
monitor/
  app.py         window, header, tabs, footer, wiring
  sources.py     SerialSource / ReplaySource - one queue, either origin
  state.py       bounded row buffer; statistics come from telemetry
  theme.py       colours, type, spacing
  widgets.py     cards, sparklines, canvas helpers
  panels/        one file per tab
```

Replay feeds recorded rows through the *same* path as the board, so there is
no second rendering path to keep correct — and a capture can be examined, or
demonstrated, with no hardware present. Starting a replay releases the serial
port, which is what otherwise makes `pjw capture` fail with access denied while
the monitor is open.

Two things in here are load-bearing and easy to undo by accident:

- **The footer is packed before the notebook.** Packed the other way round, an
  expanding panel takes everything and the controls are allocated one pixel —
  which is exactly what happened: `Start experiment` was invisible at the
  default window size, and the emotion table was clipped to two of eight rows.
  `test_monitor.py` measures this at several window sizes.
- **Statistics come from `telemetry.summarise`, not from the window.** The
  monitor used to keep its own dwell and share counters, over different windows
  from each other, so two columns of one table could not be read together.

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
