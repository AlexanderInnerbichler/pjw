#!/usr/bin/env python3
"""Compatibility entry point: `python tools/pjw.py <command>`.

The tool itself is the `pjw` package next to this file, so it can be moved to
its own repository and installed with pip. This shim keeps every command in the
project docs working from a clone with nothing installed.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from pjw.cli import main                                        # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
