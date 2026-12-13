"""Command line.

Subcommands with real parsing and real help, rather than positional indexing
into sys.argv. `pjw capture abc` now says what is wrong instead of raising a
ValueError from somewhere inside the tool.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import (build, capture, config, doctor, flash, provenance, report,
               shell, telemetry)

DESCRIPTION = """\
PJW - "Please Just Work"

Every procedure that is known to work for this project, with guards so the
failures already debugged cannot silently come back. The hard-won facts behind
those guards are in tools/NOTES.md - read that before changing anything here.
"""


def _add(sub, name: str, help_: str) -> argparse.ArgumentParser:
    return sub.add_parser(name, help=help_, description=help_)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="pjw", description=DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--repo", type=Path, default=None,
                   help="repository root (default: inferred from this file)")
    sub = p.add_subparsers(dest="cmd", metavar="<command>")

    d = _add(sub, "doctor", "full health check: tools, config, board, artefacts")
    d.add_argument("--fix", action="store_true",
                   help="repair sign commands that are missing -align")

    _add(sub, "status", "short health check")

    c = _add(sub, "config", "show resolved paths, or print a config template")
    c.add_argument("--example", action="store_true", help="print a pjw.toml template")

    s = _add(sub, "sync", "copy source of record into the model-zoo build copy")
    s.add_argument("--prune", action="store_true",
                   help="also delete files the source no longer has")

    _add(sub, "build", "build + sign (headless CubeIDE, or CMake - per profile)")
    _add(sub, "sign", "post-build only: extract the ecblob and sign with -align")
    _add(sub, "deploy", "model-zoo: regenerate the network, build, flash everything")

    a = _add(sub, "assets", "convert assets/symbols/*.png into reel sprite arrays")
    a.add_argument("rest", nargs=argparse.REMAINDER,
                   help="passed through (--size, --preview, --list, ...)")

    _add(sub, "flash", "four regions: app, weights, ecblob, FSBL")
    _add(sub, "flash-app", "app + weights + ecblob, keeping the current FSBL")
    _add(sub, "flash-emotion", "emotion network weights -> 0x70400000")
    _add(sub, "stock", "ST's known-good prebuilt image (hardware bisect)")

    rr = _add(sub, "ram-run", "load an ELF into RAM and start it (dev boot, no flash write)")
    rr.add_argument("elf", nargs="?", type=Path, help="default: the current build's ELF")

    ci = _add(sub, "check-image", "verify a signed image's payload alignment")
    ci.add_argument("file", nargs="?", type=Path, help="default: the current build")

    cap = _add(sub, "capture", "record CSV telemetry from the ST-LINK VCP")
    cap.add_argument("seconds", nargs="?", type=int, default=30)
    cap.add_argument("-o", "--out", type=Path, help="output file")
    cap.add_argument("-l", "--label", help="also write a full report with this label")
    cap.add_argument("--follow", action="store_true",
                     help="print rows live instead of recording a file")

    an = _add(sub, "analyse", "regenerate the report (md + plots) for a capture")
    an.add_argument("file", type=Path)
    an.add_argument("label", nargs="?", help="default: the file stem")

    m = _add(sub, "monitor", "live telemetry dashboard (GUI)")
    m.add_argument("--port", help="serial port (default: find the ST-LINK VCP)")
    m.add_argument("--baud", type=int, default=115200)
    m.add_argument("--replay", type=Path, help="open a capture instead of the board")

    r = _add(sub, "regs", "dump core registers (dev mode only)")
    r.add_argument("--raw", action="store_true")
    return p


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.cmd:
        parser.print_help()
        return 0

    paths = config.load(args.repo)
    shell.reset()

    if args.cmd == "doctor":
        doctor.run(paths, fix=args.fix)
    elif args.cmd == "status":
        doctor.run(paths)
    elif args.cmd == "config":
        doctor.show_config(paths, example=args.example)
    elif args.cmd == "sync":
        build.cmd_sync(paths, prune=args.prune)
    elif args.cmd == "build":
        build.cmd_build(paths)
    elif args.cmd == "sign":
        build.cmd_sign(paths)
    elif args.cmd == "deploy":
        build.cmd_deploy(paths)
    elif args.cmd == "assets":
        build.cmd_assets(paths, args.rest)
    elif args.cmd == "flash":
        flash.cmd_flash(paths)
    elif args.cmd == "flash-app":
        flash.cmd_flash_app(paths)
    elif args.cmd == "flash-emotion":
        flash.cmd_flash_emotion(paths)
    elif args.cmd == "stock":
        flash.cmd_stock(paths)
    elif args.cmd == "ram-run":
        from . import ramrun
        ramrun.run(paths, args.elf)
    elif args.cmd == "check-image":
        flash.cmd_check_image(paths, args.file)
    elif args.cmd == "capture":
        if args.follow:
            shell.head("following CSV telemetry")
            capture.follow()
            return 0
        meta = provenance.snapshot(paths, repo=paths.repo)
        meta["profile"] = paths.profile.name
        if args.label:
            meta["label"] = args.label
        out = args.out or capture.default_path(paths.data, args.label,
                                               provenance.tag(meta))
        shell.head("capture CSV telemetry")
        n = capture.record(args.seconds, out, meta=meta,
                           header_key=paths.profile.telemetry_key)
        if not n:
            shell.bad("no CSV rows captured",
                      "is `csv telemetry` ON in SETTINGS, and the board running?")
        else:
            shell.ok(f"captured {n} data rows -> {out}")
            if paths.profile.telemetry_key == "cycle":
                from . import iot_telemetry
                if args.label:
                    shell.ok(f"wrote {iot_telemetry.write_report(out, args.label).name}")
            else:
                rows = telemetry.load(out)
                report.print_summary(rows)
                if args.label:
                    for f in report.analyse(out, args.label):
                        shell.ok(f"wrote {f.name}")
    elif args.cmd == "analyse":
        shell.head(f"analysing {args.file.name}")
        if paths.profile.telemetry_key == "cycle":
            from . import iot_telemetry
            shell.ok(f"wrote {iot_telemetry.write_report(args.file, args.label or args.file.stem).name}")
            return 1 if shell.problems else 0
        try:
            for f in report.analyse(args.file, args.label or args.file.stem):
                shell.ok(f"wrote {f.name}")
        except Exception as e:                   # noqa: BLE001
            shell.bad(f"analysis failed: {e}")
    elif args.cmd == "monitor":
        from . import monitor
        opts = ["--baud", str(args.baud)]
        if args.port:
            opts += ["--port", args.port]
        if args.replay:
            opts += ["--replay", str(args.replay)]
        monitor.main(opts)
    elif args.cmd == "regs":
        from . import debug
        debug.regs(paths, raw=args.raw)

    return 1 if shell.problems else 0
