"""Profiles: the second project must not change anything about the first.

The default profile is the old behaviour, so most of these pin that down; the
rest pin the board facts of iot-nucleo that, if wrong, fail silently on the
hardware (wrong loader wedges the flash controller, wrong address never boots).
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pjw import config, flash, image, profiles                   # noqa: E402


def _write_toml(tmp_path: Path, profile: str | None) -> Path:
    body = f'[project]\nprofile = "{profile}"\n' if profile else ""
    body += f'[paths]\nrepo = "{tmp_path.as_posix()}"\nfirmware = "firmware"\n'
    (tmp_path / "pjw.toml").write_text(body)
    return tmp_path


def test_default_profile_is_the_original_project():
    assert profiles.get(None) is profiles.FER_DK
    assert config.PROJECT == profiles.FER_DK.artifact
    assert config.EXTLOADER_NAME == "MX66UW1G45G_STM32N6570-DK.stldr"
    assert flash.FLASH_MAP == profiles.FER_DK.flash_map


def test_unknown_profile_is_refused():
    with pytest.raises(ValueError, match="unknown profile"):
        profiles.get("nope")


def test_profile_is_read_from_pjw_toml(tmp_path):
    p = config.load(_write_toml(tmp_path, "iot-nucleo"))
    assert p.profile is profiles.IOT_NUCLEO
    assert p.source["profile"] == config.CONFIG_NAME


def test_missing_project_section_means_default(tmp_path):
    p = config.load(_write_toml(tmp_path, None))
    assert p.profile is profiles.FER_DK


def test_iot_paths_are_built_in_place(tmp_path):
    p = config.load(_write_toml(tmp_path, "iot-nucleo"))
    assert p.firmware == tmp_path / "firmware"         # relative to the repo
    assert p.buildcopy is None                         # no model zoo involved
    assert p.out == tmp_path / "firmware" / "build"
    assert p.elf.name == "iot_sensor.elf"
    assert p.signed_app.name == "iot_sensor_signed.bin"


def test_iot_extloader_is_the_nucleo_one(tmp_path):
    p = config.load(_write_toml(tmp_path, "iot-nucleo"))
    if p.programmer is None:
        pytest.skip("no STM32CubeProgrammer on this machine")
    assert p.extloader.name == "MX25UM51245G_STM32N6570-NUCLEO.stldr"


def test_iot_flash_map_is_one_fsbl_image():
    assert profiles.IOT_NUCLEO.flash_map == (
        ("signed image", "signed_app", "0x70000000"),)


@pytest.mark.parametrize("prof", list(profiles.PROFILES.values()))
def test_every_profile_signs_with_align(prof):
    """NOTES.md section 1. Without it the image verifies and never runs."""
    assert "-align" in prof.sign_args


def test_iot_sign_check_uses_the_profile(tmp_path):
    p = config.load(_write_toml(tmp_path, "iot-nucleo"))
    assert image.check_sign_configs(p, verbose=False) is True


def test_offset_guard_follows_the_profile(tmp_path):
    img = bytearray(0x800)
    img[0x400:0x408] = (0x34100000).to_bytes(4, "little") + \
                       (0x34180401).to_bytes(4, "little")
    f = tmp_path / "img.bin"
    f.write_bytes(bytes(img))
    assert image.check_aligned(f, verbose=False, required=0x400)
    assert not image.check_aligned(f, verbose=False, required=0x240)


def test_flash_resolver_does_not_touch_the_model_zoo(tmp_path):
    """The resolver used to build every path eagerly and raised on None."""
    p = config.load(_write_toml(tmp_path, "iot-nucleo"))
    assert flash._resolve(p, "signed_app") == p.signed_app


def test_relative_repo_is_relative_to_the_toml_not_the_cwd(tmp_path, monkeypatch):
    """A project's pjw.toml says `repo = "."`; that must not mean the cwd."""
    proj = tmp_path / "course"
    proj.mkdir()
    (proj / "pjw.toml").write_text(
        '[project]\nprofile = "iot-nucleo"\n[paths]\nrepo = "."\nfirmware = "firmware"\n')
    monkeypatch.chdir(tmp_path)                       # somewhere else entirely
    doc = config._load_toml_doc(proj)
    assert doc["_dir"] == proj
    monkeypatch.setattr(config, "_load_toml_doc", lambda _r: doc)
    p = config.load()
    assert p.repo == proj.resolve()
    assert p.firmware == proj.resolve() / "firmware"


def test_fer_dk_still_connects_hotplug():
    assert profiles.FER_DK.connect == ("mode=HOTPLUG",)


def test_iot_nucleo_connects_under_reset():
    assert profiles.IOT_NUCLEO.connect == ("mode=UR", "reset=HWrst")


def test_flash_refuses_a_board_the_profile_is_not_for(tmp_path, monkeypatch):
    """The fer-dk profile must never reach a NUCLEO (and vice versa)."""
    p = config.load(_write_toml(tmp_path, "fer-dk"))
    p.programmer = tmp_path / "STM32_Programmer_CLI.exe"
    p.programmer.write_text("")
    monkeypatch.setattr(flash, "probe_boards", lambda _p: ["NUCLEO-N657X0-Q"])
    monkeypatch.setattr(flash, "dev_mode", lambda _p: pytest.fail("must not connect"))
    assert flash.require_dev_mode(p) is False


@pytest.mark.parametrize("pins, ok", [(None, False), (0x0, False), (0x1, False),
                                      (0x3, False), (0x2, True)])
def test_nucleo_writes_only_in_dev_boot(tmp_path, monkeypatch, pins, ok):
    """Under reset the core answers in flash boot too; only BOOTSR tells.
    None = unreadable = flash boot (the boot ROM closed the debug port)."""
    p = config.load(_write_toml(tmp_path, "iot-nucleo"))
    p.programmer = tmp_path / "STM32_Programmer_CLI.exe"
    p.programmer.write_text("")
    monkeypatch.setattr(flash, "probe_boards", lambda _p: ["NUCLEO-N657X0-Q"])
    monkeypatch.setattr(flash, "dev_mode", lambda _p: "Device ID : 0x486")
    monkeypatch.setattr(flash, "read_boot_pins", lambda _p: pins)
    assert flash.require_dev_mode(p) is ok


def test_boot_pin_parse(tmp_path, monkeypatch):
    p = config.load(_write_toml(tmp_path, "iot-nucleo"))
    p.programmer = tmp_path / "x.exe"
    monkeypatch.setattr(flash.shell, "run", lambda *_a, **_k: (
        0, "  Address:      : 0x56008100\n0x56008100 : 00000002\n"))
    assert flash.read_boot_pins(p) == 0x2
    monkeypatch.setattr(flash.shell, "run", lambda *_a, **_k: (
        1, "Error: failed to read the requested memory content\n"))
    assert flash.read_boot_pins(p) is None


def test_flash_explains_a_busy_probe(tmp_path, monkeypatch, capsys):
    """A probe held elsewhere lists every field as '-': not a board mismatch."""
    p = config.load(_write_toml(tmp_path, "iot-nucleo"))
    p.programmer = tmp_path / "x.exe"
    p.programmer.write_text("")
    monkeypatch.setattr(flash, "probe_boards", lambda _p: ["-"])
    monkeypatch.setattr(flash, "dev_mode", lambda _p: pytest.fail("must not connect"))
    assert flash.require_dev_mode(p) is False
    assert "held by another program" in capsys.readouterr().out
