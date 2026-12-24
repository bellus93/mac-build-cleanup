"""Run with: python3 -m unittest discover -s tests"""

from __future__ import annotations

import json
import os
import plistlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "skills/mac-build-cleanup/scripts"))

import builds
import derived_data
import mac_system
import simulators

SCRIPT = Path(__file__).resolve().parent.parent / "skills/mac-build-cleanup/scripts/build_cleanup.py"
LONG_AGO = 1_600_000_000


def write(path: Path, old: bool = True) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * 5000)
    if old:
        os.utime(path, (LONG_AGO, LONG_AGO))
    return path


class BuildsTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.project = Path(os.path.realpath(folder.name), "app")
        write(self.project / "pubspec.yaml")
        self.build = self.project / "build"
        subprocess.run(["git", "init", "-q", str(self.project)], check=True)
        (self.project / ".gitignore").write_text("build/\n")

    def inspect(self, opened: list[str] | None = None, **options) -> builds.BuildFolder:
        return builds.inspect(str(self.build), opened or [], 30, **options)

    def test_deletes_intermediates_and_keeps_packages_and_symbols(self) -> None:
        kept = [
            "app/outputs/bundle/release/app-release.aab", "ios/ipa/App.ipa", "app/outputs/mapping/release/mapping.txt",
            "app/outputs/flutter-apk/app-prod-release.apk", "debug-info/app.android-arm64.symbols",
            "ios/archive/Runner.xcarchive/dSYMs/App.dSYM/Contents/Info.plist",
        ]
        deleted = [
            "app/outputs/flutter-apk/app-debug.apk", "app/intermediates/bundle/release/intermediary-bundle.aab",
            "cache.dill.track.dill", "ios/Debug-iphonesimulator/Runner.app/Runner",
        ]
        for name in kept + deleted:
            write(self.build / name)
        builds.delete(self.inspect())
        remaining = sorted(str(p.relative_to(self.build)) for p in self.build.rglob("*") if p.is_file())
        self.assertEqual(remaining, sorted(kept))
        self.assertFalse((self.build / "app/intermediates").exists())

    def test_link_is_removed_but_its_target_survives(self) -> None:
        target = write(self.project / "outside/source.txt")
        write(self.build / "a.o")
        (self.build / "link").symlink_to(target.parent)
        os.utime(self.build / "link", (LONG_AGO, LONG_AGO), follow_symlinks=False)
        builds.delete(self.inspect())
        self.assertFalse((self.build / "link").is_symlink())
        self.assertTrue(target.exists())

    def test_blocks_folder_with_tracked_files(self) -> None:
        write(self.build / "config.gradle")
        subprocess.run(["git", "-C", str(self.project), "add", "-f", "build/config.gradle"], check=True)
        report = self.inspect()
        self.assertIn("1 files tracked by git", report.blockers)
        with self.assertRaises(ValueError):
            builds.delete(report)
        self.assertTrue((self.build / "config.gradle").exists())

    def test_blocks_folder_not_ignored_by_git(self) -> None:
        write(self.build / "a.o")
        (self.project / ".gitignore").write_text("")
        self.assertIn("not ignored by git", self.inspect().blockers)

    def test_blocks_folder_outside_git_unless_allowed(self) -> None:
        write(self.build / "a.o")
        (self.project / ".git").rename(self.project / "not-git")
        self.assertEqual(len(self.inspect().blockers), 1)
        self.assertEqual(self.inspect(allow_no_git=True).blockers, [])

    def test_blocks_recent_and_open_folders(self) -> None:
        write(self.build / "a.o", old=False)
        report = self.inspect(opened=[str(self.build / "a.o")])
        self.assertEqual(report.blockers, ["files open in a running process", "written in the last 30 minutes"])

    def test_blocks_source_folder_named_build_and_links(self) -> None:
        other = write(self.project / "tools/build/step.sh").parent
        self.assertIn("no Flutter", builds.inspect(str(other), [], 30).blockers[0])
        self.build.symlink_to(other)
        self.assertIn("not a real folder", self.inspect().blockers[0])

    def test_find_skips_dependencies_and_sees_hidden_worktrees(self) -> None:
        for name in ("node_modules/lib", ".worktrees/one"):
            write(self.project / name / "build.gradle")
            write(self.project / name / "build/a.o")
        write(self.build / "a.o")
        self.assertEqual(
            sorted(builds.find(str(self.project))),
            sorted([str(self.build), str(self.project / ".worktrees/one/build")]),
        )


class DerivedDataTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(os.path.realpath(folder.name))

    def add(self, name: str, workspace: str) -> Path:
        info = self.root / name / "info.plist"
        info.parent.mkdir()
        info.write_bytes(plistlib.dumps({"WorkspacePath": workspace}))
        os.utime(info, (LONG_AGO, LONG_AGO))
        return info.parent

    def test_tells_deleted_projects_from_unmounted_disks(self) -> None:
        self.assertEqual(derived_data.workspace_state(str(self.root)), "exists")
        self.assertEqual(derived_data.workspace_state(str(self.root / "gone")), "missing")
        self.assertEqual(derived_data.workspace_state("/Volumes/NoSuchDisk/app"), "disk not mounted")

    def test_deletes_only_folders_directly_inside_root(self) -> None:
        folder = self.add("App-abc", "/gone/App.xcodeproj")
        nested = derived_data.inspect(str(folder), str(self.root.parent), [], 30)
        self.assertTrue(nested.blockers)
        derived_data.delete(derived_data.inspect(str(folder), str(self.root), [], 30))
        self.assertFalse(folder.exists())

    def test_shared_caches_are_not_listed(self) -> None:
        write(self.root / "ModuleCache.noindex/a.pcm")
        folder = self.add("App-abc", "/gone/App.xcodeproj")
        self.assertEqual(derived_data.find(str(self.root)), [str(folder)])
        shared = derived_data.inspect(str(self.root / "ModuleCache.noindex"), str(self.root), [], 30)
        self.assertTrue(shared.blockers)


class FakeSimctl:
    def __init__(self) -> None:
        self.deleted: list[tuple[str, ...]] = []

    def __call__(self, *args: str) -> str:
        if args[:2] == ("list", "devices"):
            return json.dumps({"devices": {
                "com.apple.CoreSimulator.SimRuntime.iOS-9-3": [
                    {"udid": "OLD", "name": "Old", "state": "Shutdown", "isAvailable": True, "dataPathSize": 1},
                ],
                "com.apple.CoreSimulator.SimRuntime.iOS-10-0": [
                    {"udid": "NEW", "name": "New", "state": "Booted", "isAvailable": True, "dataPathSize": 2},
                ],
            }})
        if args[:2] == ("runtime", "list"):
            return json.dumps({version: {
                "identifier": f"R{version}", "version": version, "deletable": True,
                "runtimeIdentifier": f"com.apple.CoreSimulator.SimRuntime.iOS-{version.replace('.', '-')}",
                "platformIdentifier": "com.apple.platform.iphonesimulator",
            } for version in ("9.3", "10.0")})
        self.deleted.append(args)
        return ""


class SimulatorsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.call = FakeSimctl()
        self.devices = {device.udid: device for device in simulators.list_devices(self.call)}
        runtimes = simulators.list_runtimes(list(self.devices.values()), self.call)
        self.runtimes = {runtime.version: runtime for runtime in runtimes}

    def test_newest_runtime_is_compared_by_number_not_by_text(self) -> None:
        self.assertTrue(self.runtimes["10.0"].newest)
        self.assertFalse(self.runtimes["9.3"].newest)

    def test_never_deletes_a_running_device_or_its_runtime(self) -> None:
        with self.assertRaises(ValueError):
            simulators.delete_device(self.devices["NEW"], self.call)
        with self.assertRaises(ValueError):
            simulators.delete_runtime(self.runtimes["10.0"], self.call)
        self.assertEqual(self.call.deleted, [])

    def test_deletes_idle_device_and_runtime(self) -> None:
        simulators.delete_device(self.devices["OLD"], self.call)
        simulators.delete_runtime(self.runtimes["9.3"], self.call)
        self.assertEqual(self.call.deleted, [("delete", "OLD"), ("runtime", "delete", "R9.3")])


class ScanCommandTest(unittest.TestCase):
    def test_missing_folder_is_an_error_instead_of_an_empty_report(self) -> None:
        result = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "scan", "/no/such/folder"], capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("Folder not found: /no/such/folder", result.stderr)
        self.assertEqual(result.stdout, "")


class OpenPathsTest(unittest.TestCase):
    def test_escaped_accents_match_the_real_folder(self) -> None:
        self.assertEqual(mac_system.decode_lsof_name(r"/a/Bello\xcc\x80/build/x"), "/a/Bello\u0300/build/x")

    def test_sibling_with_same_prefix_is_not_a_match(self) -> None:
        self.assertFalse(mac_system.is_open("/a/build", ["/a/build-tools/x"]))

    def test_sees_a_file_opened_by_this_process(self) -> None:
        with tempfile.TemporaryDirectory() as folder, open(Path(folder, "è.txt"), "w", encoding="utf-8"):
            self.assertTrue(mac_system.is_open(folder, mac_system.open_paths()))


if __name__ == "__main__":
    unittest.main()
