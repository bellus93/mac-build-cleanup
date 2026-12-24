#!/usr/bin/env python3
"""Find and delete build leftovers, DerivedData, simulators and emulators on macOS. Only --yes deletes."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from typing import Callable

import android
import builds
import derived_data
import mac_system
import simulators

FAILURES = (mac_system.CommandError, OSError, subprocess.SubprocessError, ValueError)


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    scan = commands.add_parser("scan", help="read-only report")
    scan.add_argument("roots", nargs="*", help="folders that contain your projects")
    scan.add_argument("--min-mb", type=int, default=50, help="hide smaller build folders (default 50)")
    scan.add_argument("--json", action="store_true")

    clean = commands.add_parser("clean", help="delete the listed items; a preview unless --yes is given")
    clean.add_argument("--build", action="append", default=[], metavar="PATH")
    clean.add_argument("--derived-data", action="append", default=[], metavar="PATH")
    clean.add_argument("--simulator", action="append", default=[], metavar="UDID")
    clean.add_argument("--runtime", action="append", default=[], metavar="ID")
    clean.add_argument("--emulator", action="append", default=[], metavar="NAME")
    clean.add_argument("--system-image", action="append", default=[], metavar="ID")
    clean.add_argument("--yes", action="store_true", help="really delete, with no way back")

    for command in (scan, clean):
        command.add_argument("--idle-minutes", type=int, default=30, help="protect what was written this recently")
        command.add_argument("--allow-no-git", action="store_true", help="accept build folders outside git")
        command.add_argument("--derived-data-root", default=None)
    return parser.parse_args()


def scan(options: argparse.Namespace) -> int:
    # An empty report for a mistyped folder would look like there is nothing to clean.
    missing = [item for item in options.roots if not os.path.isdir(os.path.expanduser(item))]
    if missing:
        print(f"Folder not found: {', '.join(missing)}. Pass the folder that contains your projects.", file=sys.stderr)
        return 2
    root = options.derived_data_root or derived_data.default_root()
    opened = mac_system.open_paths()
    build_paths = sorted({path for item in options.roots for path in builds.find(item)})
    with ThreadPoolExecutor(max_workers=4) as pool:
        build_jobs = [
            pool.submit(builds.inspect, path, opened, options.idle_minutes, options.allow_no_git)
            for path in build_paths
        ]
        derived_jobs = [
            pool.submit(derived_data.inspect, path, root, opened, options.idle_minutes)
            for path in derived_data.find(root)
        ]
        emulator_job = pool.submit(
            android.list_emulators, android.avd_home(), android.sdk_root(), opened, options.idle_minutes,
        )
        build_reports = [job.result() for job in build_jobs]
        derived_reports = [job.result() for job in derived_jobs]
        emulators = emulator_job.result()
    images = android.list_images(android.sdk_root(), emulators, opened)

    warnings = [] if options.roots else ["build folders not scanned: pass the folder that contains your projects"]
    devices, runtimes, snapshots = [], [], []
    try:
        devices = simulators.list_devices()
        runtimes = simulators.list_runtimes(devices)
    except mac_system.CommandError as error:
        warnings.append(f"simulators not listed: {error}")
    try:
        snapshots = mac_system.local_snapshots()
    except mac_system.CommandError as error:
        warnings.append(f"Time Machine snapshots not listed: {error}")

    shown = [item for item in build_reports if item.disposable_bytes >= options.min_mb * 1_000_000]
    report = {
        "free_bytes": mac_system.free_bytes(),
        "builds": [asdict(item) for item in sorted(shown, key=lambda item: -item.disposable_bytes)],
        "derived_data": [asdict(item) for item in sorted(derived_reports, key=lambda item: -item.size_bytes)],
        "simulators": [asdict(item) for item in devices],
        "runtimes": [asdict(item) for item in runtimes],
        "emulators": [asdict(item) for item in emulators],
        "system_images": [asdict(item) for item in images],
        "local_snapshots": snapshots,
        "warnings": warnings,
    }
    print(json.dumps(report, indent=2) if options.json else render(report, len(build_reports) - len(shown)))
    return 0


def render(report: dict, hidden: int) -> str:
    size = mac_system.gigabytes
    lines = [f"Free space: {size(report['free_bytes'])}", "", f"BUILD FOLDERS ({hidden} small ones hidden)"]
    for item in report["builds"]:
        lines.append(f"  {size(item['disposable_bytes'])}  {item['path']}  last write {_day(item['last_write'])}")
        if item["kept"]:
            lines.append(f"      keeps {size(item['kept_bytes'])}: {', '.join(item['kept'])}")
        lines += _blocked(item)
    lines += ["", "DERIVED DATA"]
    for item in report["derived_data"]:
        lines.append(f"  {size(item['size_bytes'])}  {item['path']}  last write {_day(item['last_write'])}")
        lines.append(f"      project {item['workspace_state']}: {item['workspace']}")
        lines += _blocked(item)
    lines += ["", "SIMULATORS"]
    for item in report["simulators"]:
        state = "" if item["available"] else "  UNAVAILABLE, its runtime is gone"
        lines.append(
            f"  {size(item['size_bytes'])}  {item['name']} ({item['runtime']})  {item['udid']}"
            f"  last used {item['last_used'][:10]}{state}"
        )
        lines += _blocked(item)
    lines += ["", "RUNTIMES"]
    for item in report["runtimes"]:
        newest = "  NEWEST" if item["newest"] else ""
        lines.append(
            f"  {size(item['size_bytes'])}  {item['name']}  {item['identifier']}  devices: {item['devices']}"
            f"  last used {item['last_used'][:10]}{newest}"
        )
        lines += _blocked(item)
    lines += ["", "ANDROID EMULATORS"]
    for item in report["emulators"]:
        orphan = "" if item["ini"] else "  LEFTOVER, unknown to Android Studio"
        broken = "  CANNOT START, its system image is gone" if item["image_state"] == "missing" else ""
        lines.append(
            f"  {size(item['size_bytes'])}  {item['name']}  {item['target']}"
            f"  last used {_day(item['last_write'])}{orphan}{broken}"
        )
        lines += _blocked(item)
    lines += ["", "ANDROID SYSTEM IMAGES"]
    for item in report["system_images"]:
        newest = "  NEWEST" if item["newest"] else ""
        lines.append(f"  {size(item['size_bytes'])}  {item['identifier']}{newest}")
        lines += _blocked(item)
    lines += ["", f"LOCAL TIME MACHINE SNAPSHOTS: {len(report['local_snapshots'])}"]
    return "\n".join(lines + [f"WARNING: {text}" for text in report["warnings"]])


def _blocked(item: dict) -> list[str]:
    return [f"      BLOCKED: {'; '.join(item['blockers'])}"] if item["blockers"] else []


def _day(timestamp: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(timestamp)) if timestamp else "never"


def clean(options: argparse.Namespace) -> int:
    root = options.derived_data_root or derived_data.default_root()
    failures = 0

    def handle(label: str, inspect: Callable, delete: Callable, measure: Callable) -> None:
        """Inspect right before deleting: a build may have started since the scan."""
        nonlocal failures
        try:
            item = inspect()
            if item.blockers:
                raise ValueError("; ".join(item.blockers))
            if options.yes:
                delete(item)
            print(f"{'DELETED' if options.yes else 'WOULD DELETE'}  {mac_system.gigabytes(measure(item))}  {label}")
            for kept in getattr(item, "kept", []):
                print(f"      keeps {kept}")
        except FAILURES as error:
            failures += 1
            print(f"SKIPPED  {label}: {error}")

    print(f"Free space before: {mac_system.gigabytes(mac_system.free_bytes())}")
    for path in options.build:
        handle(
            path,
            lambda: builds.inspect(path, mac_system.open_paths(), options.idle_minutes, options.allow_no_git),
            builds.delete,
            lambda item: item.disposable_bytes,
        )
    for path in options.derived_data:
        handle(
            path,
            lambda: derived_data.inspect(path, root, mac_system.open_paths(), options.idle_minutes),
            derived_data.delete,
            lambda item: item.size_bytes,
        )
    # Devices go first: a deleted runtime would leave them behind as unavailable.
    for udid in options.simulator:
        handle(
            udid,
            lambda: _pick(simulators.list_devices(), "udid", udid),
            simulators.delete_device,
            lambda item: item.size_bytes,
        )
    for identifier in options.runtime:
        handle(
            identifier,
            lambda: _pick(simulators.list_runtimes(simulators.list_devices()), "identifier", identifier),
            simulators.delete_runtime,
            lambda item: item.size_bytes,
        )
    home, sdk = android.avd_home(), android.sdk_root()

    def emulators() -> list[android.Emulator]:
        return android.list_emulators(home, sdk, mac_system.open_paths(), options.idle_minutes)

    def images() -> list[android.SystemImage]:
        # In a preview the approved emulators still exist, but they will be gone when the images are deleted.
        leaving = set() if options.yes else set(options.emulator)
        remaining = [item for item in emulators() if item.blockers or item.name not in leaving]
        return android.list_images(sdk, remaining, mac_system.open_paths())

    for name in options.emulator:
        handle(
            name,
            lambda: _pick(emulators(), "name", name),
            android.delete_emulator,
            lambda item: item.size_bytes,
        )
    for identifier in options.system_image:
        handle(
            identifier,
            lambda: _pick(images(), "identifier", identifier),
            android.delete_image,
            lambda item: item.size_bytes,
        )
    print(f"Free space after: {mac_system.gigabytes(mac_system.free_bytes())}")
    if not options.yes:
        print("Preview only: nothing was deleted. Add --yes to delete.")
    return 1 if failures else 0


def _pick(items: list, attribute: str, value: str):
    for item in items:
        if getattr(item, attribute) == value:
            return item
    raise ValueError("not found")


if __name__ == "__main__":
    arguments = parse_arguments()
    try:
        sys.exit(scan(arguments) if arguments.command == "scan" else clean(arguments))
    except mac_system.CommandError as failure:
        sys.exit(f"Stopped, nothing was deleted: {failure}")
