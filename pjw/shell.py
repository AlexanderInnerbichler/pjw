"""Console output and subprocess helpers.

Problems are recorded as they are reported, so a command can carry on doing
useful checks and still exit non-zero at the end. `doctor` depends on that: a
missing tool should not stop it from telling you about the other four.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

_C = {"g": "\033[32m", "r": "\033[31m", "y": "\033[33m", "c": "\033[36m",
      "d": "\033[90m", "0": "\033[0m"}

problems: list[str] = []


def head(m: str) -> None:  print(f"\n{_C['c']}=== {m} ==={_C['0']}")
def ok(m: str) -> None:    print(f"  {_C['g']}[ OK ]{_C['0']} {m}")
def warn(m: str) -> None:  print(f"  {_C['y']}[WARN]{_C['0']} {m}")
def note(m: str) -> None:  print(f"  {_C['d']}[info] {m}{_C['0']}")


def bad(m: str, fix: str | None = None) -> None:
    print(f"  {_C['r']}[FAIL]{_C['0']} {m}")
    if fix:
        print(f"         {_C['y']}FIX:{_C['0']} {fix}")
    problems.append(m)


def reset() -> None:
    problems.clear()


def run(cmd, cwd: Path | None = None, timeout: int | None = None):
    """Run a command, returning (returncode, combined output)."""
    proc = subprocess.run(
        [str(c) for c in cmd],
        cwd=str(cwd) if cwd else None,
        capture_output=True, text=True, errors="replace", timeout=timeout,
    )
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def require(path: Path | None, what: str, fix: str | None = None) -> bool:
    """Report a missing tool once, in a consistent way."""
    if path and Path(path).exists():
        return True
    bad(f"{what} not found", fix or "set it in pjw.toml, or see `pjw doctor`")
    return False
