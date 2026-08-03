"""Which firmware produced a capture.

A measurement nobody can trace to a build is an anecdote. Six months after the
fact - or in a viva - "median loop 66.5 ms" is only worth something if the
source it came from can be named, and the honest answer is often "a commit,
plus uncommitted edits", which is exactly the case worth recording.

So every capture carries its own provenance as comment lines, and the filename
carries enough of it to tell two runs apart at a glance.

The image hash matters more than the commit here. The board runs what was last
flashed, and this project builds far more often than it commits, so the commit
alone would frequently name source that is not what produced the numbers.
"""
from __future__ import annotations

import hashlib
import subprocess
from datetime import datetime
from pathlib import Path

#: Written as `# key: value` ahead of the CSV header.
COMMENT = "#"


def _git(repo: Path, *args: str) -> str:
    try:
        out = subprocess.run(("git", *args), cwd=repo, capture_output=True,
                             text=True, timeout=5)
        return out.stdout.strip() if out.returncode == 0 else ""
    except Exception:                                    # noqa: BLE001
        return ""                                        # no git, no repo, fine


def _image_digest(path: Path) -> str:
    """First eight hex of the signed image's SHA-256.

    This is the identity that actually matters: it is what the board is
    running, regardless of what the working tree says."""
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()[:8]
    except OSError:
        return ""


def snapshot(paths=None, repo: Path | None = None) -> dict[str, str]:
    """Everything worth knowing about where a capture came from."""
    root = repo or (paths.repo if paths and hasattr(paths, "repo") else Path.cwd())
    meta: dict[str, str] = {"recorded": datetime.now().isoformat(timespec="seconds")}

    sha = _git(root, "rev-parse", "--short=7", "HEAD")
    if sha:
        dirty = bool(_git(root, "status", "--porcelain"))
        meta["commit"] = sha + ("-dirty" if dirty else "")
        branch = _git(root, "rev-parse", "--abbrev-ref", "HEAD")
        if branch:
            meta["branch"] = branch

    image = getattr(paths, "signed_app", None) if paths else None
    if image and Path(image).exists():
        digest = _image_digest(Path(image))
        if digest:
            meta["image"] = digest
            meta["image_built"] = datetime.fromtimestamp(
                Path(image).stat().st_mtime).isoformat(timespec="seconds")
    return meta


def tag(meta: dict[str, str]) -> str:
    """The short identifier that goes in a filename.

    Prefers the image digest over the commit, for the reason in the module
    docstring. Empty when neither is known, so callers must cope."""
    if meta.get("image"):
        return meta["image"]
    commit = meta.get("commit", "")
    return commit.replace("-dirty", "d") if commit else ""


def header(meta: dict[str, str]) -> str:
    """The comment block written above the CSV header."""
    return "".join(f"{COMMENT} {k}: {v}\n" for k, v in meta.items())


def marks(path: Path) -> list[tuple[int, str]]:
    """(frame, note) for every marker stamped during recording.

    Markers sit anywhere in the file, unlike the provenance block which only
    leads it, so this scans the whole thing. They are what lets a run be
    segmented offline instead of from memory - "she turned away around here"
    is not a defensible way to cut a dataset."""
    out: list[tuple[int, str]] = []
    try:
        for line in Path(path).read_text(errors="replace").splitlines():
            line = line.strip()
            if not line.startswith(COMMENT) or "mark:" not in line:
                continue
            note = line.split("mark:", 1)[1].strip()
            frame = -1
            if "@" in note:
                note, _, tail = note.rpartition("@")
                try:
                    frame = int(tail.strip())
                except ValueError:
                    frame = -1
            out.append((frame, note.strip()))
    except OSError:
        pass
    return out


def read(path: Path) -> dict[str, str]:
    """Provenance back out of a capture. Empty for files recorded before this."""
    meta: dict[str, str] = {}
    try:
        with Path(path).open(encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line.startswith(COMMENT):
                    break                        # comments only lead the file
                key, _, value = line[1:].partition(":")
                if value:
                    meta[key.strip()] = value.strip()
    except OSError:
        pass
    return meta
