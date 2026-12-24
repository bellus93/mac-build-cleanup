"""List and delete Xcode DerivedData folders, telling which project each one belongs to."""

from __future__ import annotations

import os
import plistlib
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

import mac_system

DEFAULT_ROOT = "~/Library/Developer/Xcode/DerivedData"


@dataclass
class DerivedDataFolder:
    path: str
    workspace: str = ""
    workspace_state: str = "unknown"
    size_bytes: int = 0
    last_write: float = 0
    blockers: list[str] = field(default_factory=list)


def default_root() -> str:
    try:
        custom = mac_system.run("defaults", "read", "com.apple.dt.Xcode", "IDECustomDerivedDataLocation").strip()
    except mac_system.CommandError:
        custom = ""  # `defaults` fails when the key is missing, which means the standard location.
    # A relative value means one DerivedData per project, so there is no shared folder to list.
    return custom if custom.startswith("/") else os.path.expanduser(DEFAULT_ROOT)


def workspace_state(workspace: str) -> str:
    """Tell a deleted project from one on an unplugged disk, which would look just as missing."""
    path = Path(workspace)
    if path.exists():
        return "exists"
    if path.parts[:2] == ("/", "Volumes") and len(path.parts) > 2 and not os.path.ismount(Path(*path.parts[:3])):
        return "disk not mounted"
    return "missing"


def find(root: str) -> list[str]:
    base = Path(root)
    # Folders without info.plist (ModuleCache.noindex and the like) are shared by every project.
    return sorted(str(item.parent) for item in base.glob("*/info.plist")) if base.is_dir() else []


def inspect(path: str, root: str, opened: list[str], idle_minutes: int) -> DerivedDataFolder:
    folder = Path(os.path.abspath(os.path.expanduser(path)))
    report = DerivedDataFolder(str(folder))
    if folder.is_symlink() or not folder.is_dir() or folder.parent != Path(os.path.abspath(root)):
        report.blockers.append("not a real folder directly inside DerivedData")
        return report
    try:
        report.workspace = plistlib.loads((folder / "info.plist").read_bytes())["WorkspacePath"]
    except (OSError, KeyError, plistlib.InvalidFileException) as error:
        report.blockers.append(f"no readable project in info.plist ({type(error).__name__})")
        return report
    report.workspace_state = workspace_state(report.workspace)

    for current, _, files in os.walk(folder):
        for name in files:
            try:
                info = os.lstat(os.path.join(current, name))
            except FileNotFoundError:
                continue  # A running build replaced it: last_write reports that activity.
            report.size_bytes += info.st_blocks * 512
            report.last_write = max(report.last_write, info.st_mtime)
    if mac_system.is_open(str(folder), opened):
        report.blockers.append("files open in a running process")
    if time.time() - report.last_write < idle_minutes * 60:
        report.blockers.append(f"written in the last {idle_minutes} minutes")
    return report


def delete(report: DerivedDataFolder) -> None:
    if report.blockers:
        raise ValueError(f"{report.path}: {'; '.join(report.blockers)}")
    shutil.rmtree(report.path)
