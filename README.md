# PJW — "Please Just Work"

Build, flash and measurement tooling for an STM32N6570-DK two-stage facial
emotion recognition pipeline: a BlazeFace detector and a MobileNetV2 classifier
running on the Neural-ART NPU, driving an emotion-controlled slot machine.

Every procedure in here is one that is known to work, with guards so the
failures already debugged cannot silently come back. Several of those failures
are **silent** — the board does nothing, with a valid header, verified flash
content and a byte-identical bootloader. The reasoning behind each guard is in
**[NOTES.md](NOTES.md)**; read it before changing anything.

```bash
uv sync --all-extras          # or: pip install -e ".[all]"
uv run pjw doctor             # tools, config, board, artefacts
uv run pjw monitor            # live dashboard
```

## What it does

Four jobs, in the order you meet them.

**Find things.** Nothing is pinned to one machine. CubeIDE, the programmer, the
signing tool and the model zoo are resolved from `pjw.toml`, then `PJW_*`
environment variables, then discovery — globbing the usual install locations,
newest first. `pjw config` prints what it resolved *and where each answer came
from*, so a wrong path is visible rather than mysterious.

**Build and flash safely.** `sync` copies the source of record into the model
zoo build copy, `build` drives a headless CubeIDE build then extracts the
ecblob and signs, `flash-app` programs the application without touching the
FSBL. Two guards run before every flash, and both refuse rather than warn:

- the payload must start at `0x400`. Without `-align` the signing tool puts it
  at `0x240`, the FSBL reads the middle of the code instead of the vector
  table, and the application never executes an instruction. ST's own Makefile
  omits the flag.
- the signed image must not be older than the ELF beside it. A CubeIDE build
  stops at the ELF, so building and then flashing programs whatever the last
  *deploy* signed — an image that verifies, boots, and does not contain the
  change just compiled.

**Measure.** The firmware streams one CSV row per frame over the ST-LINK VCP.
`pjw capture` records it, `--follow` tails it, and the monitor shows it live or
replays it. Every capture carries its own provenance, and the filename carries
the firmware image digest, so a measurement can always be traced to a build.

**Analyse.** `telemetry` is the only module that knows what a row looks like —
schema, parsing and statistics. Everything else imports it, which is the fix
for a drift that twice had the tools reporting one column's value under another
column's name.

## Layout

```
pjw/
  cli.py         subcommands and dispatch
  config.py      path discovery, pjw.toml
  shell.py       console output, subprocess
  doctor.py      health check
  image.py       signed-image guards (alignment, freshness, -align)
  build.py       sync, build, sign, deploy, assets
  flash.py       flash variants, stock image, dev-mode checks
  capture.py     serial recording and --follow
  telemetry.py   THE row schema, parsing, statistics
  provenance.py  which firmware produced a capture
  report.py      markdown and figures for one capture
  assets.py      PNG -> ARGB4444 reel sprites
  debug.py       core registers
  monitor/       live dashboard (below)
tests/           85 tests, no board and no display required
```

### Monitor

```bash
uv run pjw monitor [--port COMx] [--replay capture.csv]
```

Pinned header and footer with tabs between them: **Live · Emotion · Confusion ·
Spins · Timing · Library · Compare**, and a timeline strip that works on a live
session as well as a loaded file.

```
monitor/
  app.py         window, modes, wiring
  state.py       rows, the cursor, statistics
  timeline.py    transport and the mini-map scrubber
  header.py      source badge and the KPI cards
  recorder.py    writing an experiment to disk
  sources.py     the serial reader
  theme.py       colours, type, spacing
  widgets.py     cards, sparklines, canvas helpers
  panels/        one file per tab
```

Three modes, and the window always says which one it is in:

| mode | streaming | serial port | rows |
|---|---|---|---|
| **LIVE** | yes | held | arriving |
| **OFFLINE** | no | released | kept |
| **FILE** | no | released | loaded |

Going offline is what frees the port for `pjw capture` while the window is
open.

Three things in here are load-bearing and easy to undo by accident:

- **The fixed chrome is packed before the notebook.** Packed the other way
  round, an expanding panel takes everything and the controls are allocated one
  pixel — which is what happened: the record button was invisible at the
  default window size and the emotion table was clipped to two of eight rows.
  `test_monitor.py` measures this at several window sizes.
- **Statistics come from `telemetry.summarise`.** The monitor used to keep its
  own dwell and share counters, over different windows from each other, so two
  columns of one table could not be read together.
- **A file is not a source.** It is read once and walked with a cursor, which
  is what makes scrubbing instant. There is no streaming replay any more.

## Configuration

`pjw config --example` prints a template; there is also `pjw.toml.example`.
`pjw.toml` itself is deliberately not committed — it is per-machine.

CubeIDE is discovered rather than pinned because it self-updates: the folder
still says `1.16.0` while the platform underneath is Eclipse 4.33.

## Tests

```bash
uv run pytest -q
```

No hardware, no display. They exist because every bug this tool has shipped was
mechanically detectable and shipped anyway:

- **columns matched by position** — inserting `ui_us` ahead of `loop_us` made
  every tool report render time as loop time. A capture was described as "29 ms
  loops, 33 fps" when the board was doing 71 ms and 14 fps.
- **schema drift** — the firmware header and the host's column list reached 20
  entries versus 13.
- **a dropped case** — a Makefile calls the signing tool as `$(SIGNER)`, and a
  lowercase-only match silently stopped checking both Makefiles for `-align`.
- **a crushed layout** — 772 px of content in a 640 px window.
- **source mixing** — rows still queued from the board were appended to a
  loaded capture, giving 267 rows for a 265-row file.

`test_telemetry.py` asserts the host schema still equals the header the
firmware actually prints, so those cannot drift again without a red test.

## Moving this to its own repository

It is already packaged for it: `pyproject.toml`, a `uv.lock`, a console entry
point, a `.gitignore` and a CI workflow at `.github/workflows/` that starts
working the moment this directory is a repository root.

```bash
git subtree split -P tools -b pjw          # keeps the history
cd .. && git clone -b pjw bachelor_firmware pjw && cd pjw
uv sync --all-extras && uv run pytest -q
```

Then create `pjw.toml` pointing at the firmware:

```toml
repo     = "C:/path/to/bachelor_firmware"
modelzoo = "C:/path/to/stm32ai-modelzoo-services"
```

Two things stay project-specific and would become configuration rather than
code: the flash memory map in `flash.py`, and `PROJECT`/`DEPLOY_CFG` in
`config.py`. The column names in `telemetry.py` are firmware-specific by
design — they are checked against the firmware's own header by a test, so they
should move only alongside it.

## Licence and third-party tools

PJW is [MIT licensed](LICENSE).

It contains no STMicroelectronics code. It *invokes* ST's command line tools —
STM32CubeIDE, `STM32_Programmer_CLI`, `STM32_SigningTool_CLI` — as separate
processes, and ships none of them: they are discovered on the machine, where
you installed them under ST's own terms. What PJW encodes about them is
interface detail (flash addresses, command flags, the `0x400` payload offset),
not their software.

The firmware this drives is a different matter, and lives in a different
repository. It derives from ST's `STM32N6-GettingStarted-FaceDetection`
example, whose components are variously **SLA0044** (ST's own terms —
redistribution for use on ST devices only), **BSD-3-Clause** and
**Apache-2.0**. Those licences and notices stay exactly where ST put them; the
MIT licence here covers this directory alone.

STM32 is a trademark of STMicroelectronics. This project is not affiliated with
or endorsed by ST.
