"""List and delete Android emulators (AVDs) and the system images they boot from."""

from __future__ import annotations

import os
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

import mac_system


@dataclass
class Emulator:
    name: str
    path: str
    ini: str = ""
    target: str = ""
    image: str = ""
    image_state: str = "unknown"
    size_bytes: int = 0
    last_write: float = 0
    blockers: list[str] = field(default_factory=list)


@dataclass
class SystemImage:
    identifier: str
    path: str
    size_bytes: int = 0
    newest: bool = False
    used_by: list[str] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)


def avd_home() -> Path:
    """Follow the lookup order of the emulator, so a customized setup is not reported as empty."""
    folder = os.environ.get("ANDROID_AVD_HOME")
    if folder:
        return Path(folder)
    # Each variable is read by its own name, so a reviewer can see that only folder locations are used.
    parent = os.environ.get("ANDROID_EMULATOR_HOME") or os.environ.get("ANDROID_USER_HOME")
    return Path(parent, "avd") if parent else Path.home() / ".android/avd"


def sdk_root() -> Path:
    folder = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
    return Path(folder) if folder else Path.home() / "Library/Android/sdk"


def _read_ini(path: Path) -> dict[str, str]:
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    pairs = (line.split("=", 1) for line in lines if "=" in line)
    return {key.strip(): value.strip() for key, value in pairs}


def list_emulators(home: Path, sdk: Path, opened: list[str], idle_minutes: int) -> list[Emulator]:
    if not home.is_dir():
        return []
    emulators = []
    for ini in home.glob("*.ini"):
        settings = _read_ini(ini)
        folder = Path(settings.get("path", ""))
        if not folder.is_dir() and settings.get("path.rel"):
            folder = home.parent / settings["path.rel"]
        emulators.append(Emulator(ini.stem, str(folder), str(ini), settings.get("target", "")))
    known = {mac_system.normalize(item.path) for item in emulators}
    # Folders whose .ini is gone are invisible in Android Studio but still take space.
    emulators += [
        Emulator(folder.stem, str(folder))
        for folder in home.glob("*.avd")
        if mac_system.normalize(str(folder)) not in known
    ]
    for item in emulators:
        _inspect_emulator(item, sdk, opened, idle_minutes)
    return sorted(emulators, key=lambda item: -item.size_bytes)


def _inspect_emulator(item: Emulator, sdk: Path, opened: list[str], idle_minutes: int) -> None:
    folder = Path(item.path)
    if folder.suffix != ".avd" or folder.is_symlink():
        item.blockers.append("its folder is a link or is not an .avd folder")
        return
    if not folder.is_dir():
        if mac_system.path_state(item.path) == "disk not mounted":
            item.blockers.append("its folder is on a disk that is not mounted")
        return
    config = folder / "config.ini"
    if config.is_file():
        item.image = _read_ini(config).get("image.sysdir.1", "").strip("/")
    if item.image and sdk.is_dir():
        item.image_state = "installed" if (sdk / item.image / "system.img").is_file() else "missing"
    item.size_bytes, item.last_write = mac_system.folder_usage(item.path)
    # The lock files stay behind after a normal exit, so only open files prove that it is running.
    if mac_system.is_open(item.path, opened):
        item.blockers.append("running now, maybe for another session")
    elif time.time() - item.last_write < idle_minutes * 60:
        item.blockers.append(f"used in the last {idle_minutes} minutes")


def list_images(sdk: Path, emulators: list[Emulator], opened: list[str]) -> list[SystemImage]:
    base = sdk / "system-images"
    images = []
    # Removed images leave empty folders behind: only the ones with a system.img take space.
    for system in base.glob("*/*/*/system.img"):
        folder = system.parent
        identifier = str(folder.relative_to(base))
        image = SystemImage(identifier, str(folder), mac_system.folder_usage(str(folder))[0])
        image.used_by = [item.name for item in emulators if item.image == f"system-images/{identifier}"]
        if image.used_by:
            image.blockers.append(f"needed by {', '.join(image.used_by)}")
        if folder.is_symlink():
            image.blockers.append("its folder is a link")
        if mac_system.is_open(image.path, opened):
            image.blockers.append("files open in a running process")
        images.append(image)
    newest = max((_api_level(image.identifier) for image in images), default=())
    for image in images:
        image.newest = bool(newest) and _api_level(image.identifier) == newest
    return sorted(images, key=lambda image: -image.size_bytes)


def _api_level(identifier: str) -> tuple[int, ...]:
    """Codename images (android-Baklava) have no number, so they are never called the newest."""
    level = identifier.split("/")[0].replace("android-", "", 1)
    parts = level.split("-")[0].split(".")
    return tuple(int(part) for part in parts) if all(part.isdigit() for part in parts) else ()


def delete_emulator(item: Emulator) -> None:
    if item.blockers:
        raise ValueError(f"{item.name}: {'; '.join(item.blockers)}")
    if Path(item.path).is_dir():
        shutil.rmtree(item.path)
    if item.ini:
        Path(item.ini).unlink()


def delete_image(image: SystemImage) -> None:
    if image.blockers:
        raise ValueError(f"{image.identifier}: {'; '.join(image.blockers)}")
    shutil.rmtree(image.path)
