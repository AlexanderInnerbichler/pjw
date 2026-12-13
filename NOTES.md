# NOTES — hard-won facts

Every item here cost real debugging time, and most of them are **silent**: the
board simply does nothing, or a number is quietly wrong. The guards in `pjw`
exist to make each one impossible to hit twice. Read this before changing the
tool.

These used to live in a 104-line module docstring. They are documentation, not
code, so they live here now.

---

## 1. THE BIG ONE — sign with `-align` (cost a full day)

The STM32N6 FSBL loads the signed payload from offset `0x400`.
`STM32_SigningTool_CLI` only puts it there when given **`-align`**:

> `--align` : Align the payload to the 0x400 offset by adding padding bytes at
> the beginning of the payload. Applicable only with header v2.3 for MCUs.

**ST's own Makefile and README omit the flag.** Without it the payload lands at
`0x240`, the FSBL reads the middle of the code instead of the vector table, and
the application **never executes a single instruction** — with no error
anywhere: valid header, verified flash content, byte-identical FSBL, black
screen.

| image | payload | SP | PC | result |
|---|---|---|---|---|
| ours, no `-align` | `0x240` | `0x34100000` | `0x3401BF95` | dead |
| ST prebuilt | `0x400` | `0x34100000` | `0x3401C031` | boots |
| ours, `-align` | `0x400` | `0x34100000` | `0x3401BF95` | boots |

`doctor` checks every sign command and the built image. `flash` **refuses** a
misaligned image. Covered by `tests/test_image.py`.

## 2. Boot mode — one switch on the DK

    dev mode        = RIGHT -> flashing / debugging
    boot from flash = LEFT  -> running the firmware

Power-cycle after changing it.

- "Unable to get core ID" in boot-from-flash is **expected**, not a fault.
- In dev mode the core idles in the boot ROM, so `PC = 0x1800xxxx` means nothing.

## 3. Flash map (external XSPI2 NOR)

    0x70000000  FSBL              FSBL/ai_fsbl.hex (signed)
    0x70100000  signed app        <proj>_signed.bin
    0x70380000  detector weights  network_atonbuf.xSPI2.bin
    0x70400000  emotion weights   emotion_data.hex (412 kB)
    0x71380000  ecblob            ModelZoo/ecblob.bin

## 4. NEVER write external flash without `-el`

It fails mid-sector ("failed to download Sector[0]") and **wedges the flash
controller**: every later write, including ones that worked seconds earlier,
then fails with "failed to erase memory". Recovery is unplugging and replugging
the USB cable — a reset press is not enough. Every write in this tool passes
`-el`.

## 5. The model-zoo deploy does a COMPLETE flash

`build.py` gates `--extload` and the FSBL/ecblob/weights steps on
`serial_number`, but auto-fills it from the connected board, so with the board
attached everything is flashed. Do **not** set `stlink_serial_number` in the
YAML: config validation coerces it to `"inf"`.

## 6. Things that are NOT the problem (all measured)

Power (LD5 green, 3.28 V, JP2=STLK) · the FSBL (byte-identical to ST's) ·
signing header fields · flash content (verified by read-back) · the toolchain ·
CubeIDE's version — the folder name lies, it self-updated to Eclipse 4.33.
That last one is why the tool globs for the newest plugin instead of pinning.

## 7. Diagnostic limits

UART on the ST-LINK VCP produces nothing at boot. A bare `ST-LINK_gdbserver`
cannot load into secure AXISRAM ("Cannot access memory at 0x34000fa4"). `-r32`
needs size `0x20`, and read-back is board-state flaky — the write-time
"Download verified successfully" is authoritative.

## 8. The CubeIDE build does NOT sign

The headless build stops at the ELF. Signing and splitting the ecblob out of it
are the model-zoo build machinery's post-build steps, so they run during
`deploy` but not during `build`. Without them, `flash-app` programs whatever
`_signed.bin` the last deploy left — an image that is correctly aligned,
verifies, boots, and **does not contain the change just compiled**. It looks
exactly like "my code change did nothing".

`build` now runs the three post-build steps itself, and `flash` refuses an image
older than the ELF.

## 9. Telemetry columns are matched by NAME, never by position

The firmware prints a header; the host matches against it. Position-indexing
broke twice — inserting `ui_us` ahead of `loop_us` made every tool report the
render time as the loop time, and a capture was described as "29 ms loops,
33 fps" when the board was doing 71 ms and 14 fps.

The schema lives in exactly one place, `pjw/telemetry.py`, and
`tests/test_telemetry.py` asserts it still equals the firmware's own header.

## 10. `loop_us` is a period, not a duration

It is measured start-of-iteration to start-of-iteration. Measuring "work done
inside the loop" is wrong here: the application calls `MSM_PerfCsv()` *after*
the measurement, so a blocking `printf` lands outside it but still consumes
time, leaving the next iteration less to spend waiting for the camera — and
that wait *is* inside. Turning telemetry on therefore made the measured frame
rate go **up** while the true rate went down.

## 11. The loop is camera-bound, and quantised

The sensor runs at 30 fps and the NN pipe is armed in snapshot mode each
iteration, so a capture costs a wait for VSYNC plus a whole frame — settling
near two frame periods. Loop times therefore cluster at multiples of 33.3 ms
rather than spreading out. If a capture shows a smooth distribution, something
has changed. See `docs/measurements.md`.

## 8. NUCLEO-N657X0-Q (profile iot-nucleo)

- **HOTPLUG never finds the core**, in any boot mode ("Unable to get core
  ID"). A connect under reset (`mode=UR reset=HWrst`) does, and the profile
  uses it. It works in **flash boot too**, so a reachable core says nothing
  about the jumpers. Writing external flash from flash boot fails with
  "failed to erase memory" and wedges the controller (section 4).
- **Read the boot pins, don't trust the labels.** `SYSCFG_BOOTSR` at
  `0x56008100` (bit 0 BOOT0, bit 1 BOOT1) holds the latched levels. The
  board read `0x3` while "in flash boot": the boot ROM sat in the
  serial-bootloader loop (PC 0x18003514), AXISRAM stayed empty, no UART
  output. The image itself was fine. Loaded into RAM by gdb (`load`, VTOR,
  SP, PC = Reset_Handler) it ran to the ThreadX scheduler. With both pins at
  0 it booted from flash. In flash boot the BOOTSR read fails, because the
  boot ROM closes debug. That failure is itself the confirmation.
- The user LEDs are **active-low** (LD1 blue PG8, LD2 red PG10, LD3 green PG0).
