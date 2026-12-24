"""List and delete Apple simulators and their runtimes through simctl."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Callable

import mac_system

Simctl = Callable[..., str]


@dataclass
class Device:
    udid: str
    name: str
    runtime: str
    size_bytes: int
    last_used: str
    booted: bool
    available: bool
    blockers: list[str] = field(default_factory=list)


@dataclass
class Runtime:
    identifier: str
    name: str
    platform: str
    version: str
    size_bytes: int
    last_used: str
    newest: bool = False
    devices: int = 0
    blockers: list[str] = field(default_factory=list)


def simctl(*args: str) -> str:
    return mac_system.run("xcrun", "simctl", *args)


def list_devices(call: Simctl = simctl) -> list[Device]:
    devices = []
    for runtime, entries in json.loads(call("list", "devices", "-j"))["devices"].items():
        for entry in entries:
            booted = entry["state"] != "Shutdown"
            devices.append(Device(
                udid=entry["udid"],
                name=entry["name"],
                runtime=runtime.rsplit(".", 1)[-1],
                size_bytes=entry.get("dataPathSize", 0),
                last_used=entry.get("lastUsedAt") or entry.get("lastBootedAt") or "never",
                booted=booted,
                available=entry.get("isAvailable", False),
                blockers=["running now, maybe for another session"] if booted else [],
            ))
    return sorted(devices, key=lambda device: -device.size_bytes)


def list_runtimes(devices: list[Device], call: Simctl = simctl) -> list[Runtime]:
    runtimes = []
    for entry in json.loads(call("runtime", "list", "-j")).values():
        name = entry["runtimeIdentifier"].rsplit(".", 1)[-1]
        hosted = [device for device in devices if device.runtime == name]
        blockers = [f"{device.name} is running on it" for device in hosted if device.booted]
        if not entry.get("deletable", False):
            blockers.append("simctl reports it as not deletable")
        runtimes.append(Runtime(
            identifier=entry["identifier"],
            name=name,
            platform=entry["platformIdentifier"].rsplit(".", 1)[-1],
            version=entry["version"],
            size_bytes=entry.get("sizeBytes", 0),
            last_used=entry.get("lastUsedAt") or "never",
            devices=len(hosted),
            blockers=blockers,
        ))
    for runtime in runtimes:
        same_platform = [_version_key(other.version) for other in runtimes if other.platform == runtime.platform]
        runtime.newest = _version_key(runtime.version) == max(same_platform)
    return runtimes


def _version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def delete_device(device: Device, call: Simctl = simctl) -> None:
    if device.blockers:
        raise ValueError(f"{device.name} ({device.udid}): {'; '.join(device.blockers)}")
    call("delete", device.udid)


def delete_runtime(runtime: Runtime, call: Simctl = simctl) -> None:
    if runtime.blockers:
        raise ValueError(f"{runtime.name}: {'; '.join(runtime.blockers)}")
    call("runtime", "delete", runtime.identifier)
