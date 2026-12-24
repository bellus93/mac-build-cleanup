"""Find Flutter, Gradle and Xcode `build` folders and delete only what a new build recreates."""

from __future__ import annotations

import os
import subprocess
import time
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from pathlib import Path

import mac_system

PROJECT_MARKERS = (
    "pubspec.yaml", "build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts", "*.xcodeproj",
)
SKIPPED_FOLDERS = {"node_modules", ".git", "Pods", ".dart_tool", ".gradle", ".symlinks", "DerivedData"}

# Shipped packages and the symbols that decode their crash reports: a rebuild never yields the same ones.
KEPT_FOLDERS = ("*.xcarchive", "debug-info", "symbols", "native-debug-symbols*")
KEPT_FILES = (
    "*.aab", "*.ipa", "*.dmg", "*.pkg", "*release*.apk", "mapping.txt", "*.symbols", "native-debug-symbols*",
)


@dataclass
class BuildFolder:
    path: str
    disposable_bytes: int = 0
    kept_bytes: int = 0
    kept: list[str] = field(default_factory=list)
    last_write: float = 0
    blockers: list[str] = field(default_factory=list)


def is_kept(relative: Path) -> bool:
    # Gradle leaves unsigned copies of the packages under intermediates; the real ones are under outputs.
    if "intermediates" in relative.parts:
        return False
    names = [part.lower() for part in relative.parts]
    if any(fnmatchcase(name, pattern) for name in names for pattern in KEPT_FOLDERS):
        return True
    return any(fnmatchcase(names[-1], pattern) for pattern in KEPT_FILES)


def has_project_marker(folder: Path) -> bool:
    return any(next(folder.glob(marker), None) is not None for marker in PROJECT_MARKERS)


def find(root: str, max_depth: int = 9) -> list[str]:
    found = []
    base = os.path.abspath(os.path.expanduser(root))
    for current, folders, _ in os.walk(base):
        depth = len(Path(current).relative_to(base).parts)
        if "build" in folders:
            folders.remove("build")
            if has_project_marker(Path(current)):
                found.append(os.path.join(current, "build"))
        folders[:] = [name for name in folders if name not in SKIPPED_FOLDERS] if depth < max_depth else []
    return found


def _git(folder: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, timeout=60)


def _git_blocker(build: Path, allow_no_git: bool) -> str | None:
    if _git(build.parent, "rev-parse", "--is-inside-work-tree").returncode != 0:
        return None if allow_no_git else "not in a git repository, so nothing proves it is generated"
    tracked = _git(build.parent, "ls-files", "--", "build")
    if tracked.returncode != 0:
        return f"git ls-files failed: {tracked.stderr.strip()}"
    if tracked.stdout.strip():
        return f"{len(tracked.stdout.splitlines())} files tracked by git"
    if _git(build.parent, "check-ignore", "-q", "build/").returncode != 0:
        return "not ignored by git"
    return None


def inspect(path: str, opened: list[str], idle_minutes: int, allow_no_git: bool = False) -> BuildFolder:
    build = Path(os.path.abspath(os.path.expanduser(path)))
    report = BuildFolder(str(build))
    if build.name != "build" or build.is_symlink() or not build.is_dir():
        report.blockers.append("not a real folder named build")
        return report
    if not has_project_marker(build.parent):
        report.blockers.append("no Flutter, Gradle or Xcode project next to it")
        return report

    git_blocker = _git_blocker(build, allow_no_git)
    if git_blocker:
        report.blockers.append(git_blocker)
    if mac_system.is_open(str(build), opened):
        report.blockers.append("files open in a running process")

    kept = set()
    for current, folders, files in os.walk(build):
        links = [name for name in folders if os.path.islink(os.path.join(current, name))]
        for name in files + links:
            entry = Path(current, name)
            relative = entry.relative_to(build)
            try:
                info = entry.lstat()
            except FileNotFoundError:
                continue  # A running build replaced it: last_write reports that activity.
            report.last_write = max(report.last_write, info.st_mtime)
            if is_kept(relative):
                report.kept_bytes += info.st_blocks * 512
                kept.add(_kept_root(relative))
            else:
                report.disposable_bytes += info.st_blocks * 512
    report.kept = sorted(kept)
    if time.time() - report.last_write < idle_minutes * 60:
        report.blockers.append(f"written in the last {idle_minutes} minutes")
    return report


def _kept_root(relative: Path) -> str:
    """Name an archive once instead of listing the thousands of files inside it."""
    for index, part in enumerate(relative.parts[:-1]):
        if any(fnmatchcase(part.lower(), pattern) for pattern in KEPT_FOLDERS):
            return str(Path(*relative.parts[: index + 1]))
    return str(relative)


def delete(report: BuildFolder) -> None:
    if report.blockers:
        raise ValueError(f"{report.path}: {'; '.join(report.blockers)}")
    build = Path(report.path)
    for current, folders, files in os.walk(build, topdown=False):
        for name in files + folders:
            entry = Path(current, name)
            if is_kept(entry.relative_to(build)):
                continue
            if entry.is_symlink() or not entry.is_dir():
                entry.unlink(missing_ok=True)
            elif not any(entry.iterdir()):
                entry.rmdir()
