"""Tests for the signed-image guards.

The alignment rule cost a full day to find: without `-align` the payload lands
at 0x240, the FSBL reads the middle of the code instead of the vector table,
and the application never executes an instruction - with no error anywhere.
These build the two images synthetically and check the guard tells them apart.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pjw import image, shell                                     # noqa: E402


def _fake_signed(path: Path, payload_at: int) -> Path:
    """A header of plausible junk, then a vector table: SP and PC in AXISRAM."""
    blob = bytearray(b"\xA5" * payload_at)
    blob += (0x34100000).to_bytes(4, "little")     # initial stack pointer
    blob += (0x3401F7BD).to_bytes(4, "little")     # reset vector
    blob += b"\x00" * 64
    path.write_bytes(bytes(blob))
    return path


def test_finds_the_payload_offset(tmp_path):
    assert image.payload_offset(_fake_signed(tmp_path / "a.bin", 0x400)) == 0x400
    assert image.payload_offset(_fake_signed(tmp_path / "b.bin", 0x240)) == 0x240


def test_accepts_an_aligned_image(tmp_path):
    shell.reset()
    assert image.check_aligned(_fake_signed(tmp_path / "ok.bin", 0x400), verbose=False)
    assert not shell.problems


def test_rejects_the_unaligned_image_that_silently_never_boots(tmp_path):
    shell.reset()
    assert not image.check_aligned(_fake_signed(tmp_path / "no.bin", 0x240), verbose=False)


def test_rejects_a_file_with_no_vector_table(tmp_path):
    junk = tmp_path / "junk.bin"
    junk.write_bytes(b"\x11" * 4096)
    assert not image.check_aligned(junk, verbose=False)


def test_rejects_a_missing_image(tmp_path):
    assert not image.check_aligned(tmp_path / "nope.bin", verbose=False)


# --- the -align flag in the build configuration ---------------------------
SIGN_OK = ('\tSTM32_SigningTool_CLI -s -bin app.bin -nk -t ssbl -hv 2.3 '
           '-align -o app_signed.bin\n')
SIGN_BAD = ('\tSTM32_SigningTool_CLI -s -bin app.bin -nk -t ssbl -hv 2.3 '
            '-o app_signed.bin\n')


class _Paths:
    def __init__(self, root):
        self.buildcopy = root


def _write(root: Path, body: str) -> _Paths:
    f = root / "stmaic_STM32N6570-DK.conf"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(body)
    return _Paths(root)


def test_detects_a_sign_command_missing_align(tmp_path):
    assert not image.check_sign_configs(_write(tmp_path, SIGN_BAD), verbose=False)


def test_accepts_a_sign_command_with_align(tmp_path):
    assert image.check_sign_configs(_write(tmp_path, SIGN_OK), verbose=False)


def test_fix_inserts_align_and_is_idempotent(tmp_path):
    p = _write(tmp_path, SIGN_BAD)
    assert image.fix_sign_configs(p) == 1
    assert image.check_sign_configs(p, verbose=False)
    assert image.fix_sign_configs(p) == 0, "fixing twice must not double the flag"


# A Makefile invokes the tool through a variable, so the tool NAME is not
# literally in the line and its case is not lowercase. Dropping the uppercase
# clause during the package refactor silently stopped both Makefiles from being
# checked at all - the guard reported OK on 2 files instead of 4.
SIGN_MAKEFILE_BAD = ("\t$(SIGNER) -s -bin $< -nk -t ssbl -hv 2.3 "
                     "-o $(BUILD_DIR)/$(TARGET)_sign.bin\n")


def test_matches_a_makefile_invoking_the_tool_by_variable(tmp_path):
    root = tmp_path / "mk"
    (root / "Application" / "STM32N6570-DK").mkdir(parents=True)
    (root / "Application" / "STM32N6570-DK" / "Makefile").write_text(SIGN_MAKEFILE_BAD)
    p = _Paths(root)
    assert not image.check_sign_configs(p, verbose=False), (
        "$(SIGNER) must be recognised - otherwise the Makefiles are skipped "
        "and the -align guard silently covers half of what it claims")
    assert image.fix_sign_configs(p) == 1
    assert image.check_sign_configs(p, verbose=False)


def test_freshness_rejects_an_image_older_than_the_elf(tmp_path):
    import os, time

    class P:
        elf = tmp_path / "app.elf"
        signed_app = tmp_path / "app_signed.bin"

    P.signed_app.write_bytes(b"x")
    time.sleep(0.01)
    P.elf.write_bytes(b"y")
    os.utime(P.elf, (time.time(), time.time() + 600))   # ELF 10 min newer
    assert not image.check_fresh(P, verbose=False)

    os.utime(P.signed_app, (time.time(), time.time() + 900))
    assert image.check_fresh(P, verbose=False)
