"""Thin wrappers around the macOS commands the cleanup relies on."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import unicodedata
from pathlib import Path

DATA_VOLUME = "/System/Volumes/Data"
_ESCAPED_BYTES = re.compile(r"(?:\\x[0-9a-f]{2})+")


class CommandError(RuntimeError):
    """A command the cleanup depends on failed, so its answer cannot be trusted."""


def run(*args: str, timeout: int = 120) -> str:
    try:
        result = subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise CommandError(f"{args[0]}: {error}") from error
    if result.returncode != 0:
        raise CommandError(f"{' '.join(args[:3])}: {result.stderr.strip() or f'exit code {result.returncode}'}")
    return result.stdout


def normalize(path: str) -> str:
    """Resolve links and unify Unicode, because /tmp and accented names have two spellings on macOS."""
    return unicodedata.normalize("NFC", os.path.realpath(path))


def decode_lsof_name(name: str) -> str:
    """lsof prints non-ASCII bytes as \\xNN, which would never match a real path."""
    return _ESCAPED_BYTES.sub(
        lambda match: bytes.fromhex(match.group().replace("\\x", "")).decode("utf-8", "replace"),
        name,
    )


def open_paths() -> list[str]:
    """Every path the current user's processes hold open, working directories included."""
    try:
        result = subprocess.run(
            ["lsof", "-n", "-P", "-u", str(os.getuid()), "-Fn"],
            capture_output=True, text=True, errors="replace", timeout=90,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise CommandError(f"lsof: {error}") from error
    # lsof exits with 1 when it cannot read some process, even if the rest of the list is good.
    names = [line[1:] for line in result.stdout.splitlines() if line.startswith("n/")]
    if not names:
        raise CommandError("lsof returned no open files, so nothing can be proven idle")
    return [unicodedata.normalize("NFC", decode_lsof_name(name)) for name in names]


def is_open(folder: str, paths: list[str]) -> bool:
    root = normalize(folder)
    return any(path == root or path.startswith(root + os.sep) for path in paths)


def path_state(name: str) -> str:
    """Tell a deleted item from one on an unplugged disk, which would look just as missing."""
    path = Path(name)
    if path.exists():
        return "exists"
    if path.parts[:2] == ("/", "Volumes") and len(path.parts) > 2 and not os.path.ismount(Path(*path.parts[:3])):
        return "disk not mounted"
    return "missing"


def folder_usage(folder: str) -> tuple[int, float]:
    """Bytes really allocated, since disk images are sparse, and the time of the last write."""
    size, last_write = 0, 0.0
    for current, _, files in os.walk(folder):
        for name in files:
            try:
                info = os.lstat(os.path.join(current, name))
            except FileNotFoundError:
                continue  # A running program replaced it: last_write reports that activity.
            size += info.st_blocks * 512
            last_write = max(last_write, info.st_mtime)
    return size, last_write


def free_bytes() -> int:
    return shutil.disk_usage(DATA_VOLUME if os.path.isdir(DATA_VOLUME) else "/").free


def local_snapshots() -> list[str]:
    output = run("tmutil", "listlocalsnapshots", DATA_VOLUME, timeout=30)
    return [line.strip() for line in output.splitlines() if line.startswith("com.apple.TimeMachine")]


def gigabytes(size: int) -> str:
    return f"{size / 1e9:.2f} GB"
