"""Run with: python3 -m unittest discover -s tests"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "skills/mac-build-cleanup/scripts/build_cleanup.py"
sys.path.insert(0, str(SCRIPT.parent))

import android

LONG_AGO = 1_600_000_000
SYSTEM_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"


class AndroidTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(os.path.realpath(folder.name))
        self.home = self.root / "user/avd"
        self.sdk = self.root / "sdk"
        self.home.mkdir(parents=True)
        self.sdk.mkdir()

    def write(self, path: Path, text: str = "x") -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        os.utime(path, (LONG_AGO, LONG_AGO))
        return path

    def add_emulator(self, name: str, image: str) -> Path:
        folder = self.home / f"{name}.avd"
        self.write(self.home / f"{name}.ini", f"path={folder}\npath.rel=avd/{name}.avd\ntarget=android-35\n")
        self.write(folder / "config.ini", f"image.sysdir.1=system-images/{image}/\n")
        self.write(folder / "userdata-qemu.img.qcow2", "data" * 5000)
        return folder

    def add_image(self, identifier: str) -> Path:
        return self.write(self.sdk / "system-images" / identifier / "system.img").parent

    def emulators(self, opened: list[str] | None = None) -> dict[str, android.Emulator]:
        return {item.name: item for item in android.list_emulators(self.home, self.sdk, opened or [], 30)}

    def images(self) -> dict[str, android.SystemImage]:
        found = android.list_images(self.sdk, list(self.emulators().values()), [])
        return {item.identifier: item for item in found}

    def run_python(self, *args: str, **variables: str) -> subprocess.CompletedProcess:
        """Start from an empty environment, so the settings of this Mac never reach the test."""
        return subprocess.run(
            [sys.executable, "-B", *args], capture_output=True, text=True, cwd=SCRIPT.parent,
            env={"PATH": SYSTEM_PATH, **variables},
        )

    def run_clean(self, *args: str) -> subprocess.CompletedProcess:
        return self.run_python(
            str(SCRIPT), "clean", *args, ANDROID_AVD_HOME=str(self.home), ANDROID_HOME=str(self.sdk),
        )

    def folders_with(self, **variables: str) -> tuple[str, ...]:
        code = "import android; print(android.avd_home(), android.sdk_root())"
        return tuple(self.run_python("-c", code, HOME="/Users/dev", **variables).stdout.split())

    def test_finds_customized_folders_in_the_order_of_the_android_tools(self) -> None:
        default_home, default_sdk = "/Users/dev/.android/avd", "/Users/dev/Library/Android/sdk"
        homes = {"ANDROID_AVD_HOME": "/a", "ANDROID_EMULATOR_HOME": "/e", "ANDROID_USER_HOME": "/u"}
        sdks = {"ANDROID_HOME": "/sdk", "ANDROID_SDK_ROOT": "/old-sdk"}
        self.assertEqual(self.folders_with(), (default_home, default_sdk))
        self.assertEqual(self.folders_with(**homes, **sdks), ("/a", "/sdk"))
        self.assertEqual(self.folders_with(**{**homes, "ANDROID_AVD_HOME": ""}), ("/e/avd", default_sdk))
        self.assertEqual(self.folders_with(ANDROID_USER_HOME="/u"), ("/u/avd", default_sdk))
        self.assertEqual(self.folders_with(ANDROID_HOME="", ANDROID_SDK_ROOT="/old-sdk"), (default_home, "/old-sdk"))

    def test_deletes_emulator_with_its_ini_and_leaves_the_others(self) -> None:
        old, other = self.add_emulator("Old", "android-35/g/arm"), self.add_emulator("Other", "android-35/g/arm")
        android.delete_emulator(self.emulators()["Old"])
        self.assertFalse(old.exists() or (self.home / "Old.ini").exists())
        self.assertTrue(other.exists() and (self.home / "Other.ini").exists())

    def test_reports_emulator_whose_image_is_gone(self) -> None:
        self.add_image("android-35/g/arm")
        self.add_emulator("Works", "android-35/g/arm")
        self.add_emulator("Broken", "android-37.0/g/arm")
        found = self.emulators()
        self.assertEqual((found["Works"].image_state, found["Broken"].image_state), ("installed", "missing"))

    def test_finds_leftover_folder_without_ini(self) -> None:
        (self.home / "Ghost.avd/snapshots").mkdir(parents=True)
        ghost = self.emulators()["Ghost"]
        self.assertEqual((ghost.ini, ghost.blockers), ("", []))
        android.delete_emulator(ghost)
        self.assertFalse((self.home / "Ghost.avd").exists())

    def test_emulator_reached_through_a_link_is_not_a_leftover(self) -> None:
        self.add_emulator("Phone", "android-35/g/arm")
        (self.root / "alias").symlink_to(self.home)
        self.write(self.home / "Phone.ini", f"path={self.root}/alias/Phone.avd\n")
        found = android.list_emulators(self.home, self.sdk, [], 30)
        self.assertEqual([(item.name, bool(item.ini)) for item in found], [("Phone", True)])

    def test_never_deletes_running_or_recent_emulator(self) -> None:
        folder = self.add_emulator("Busy", "android-35/g/arm")
        running = self.emulators(opened=[str(folder / "userdata-qemu.img.qcow2")])["Busy"]
        self.assertIn("running now", running.blockers[0])
        with self.assertRaises(ValueError):
            android.delete_emulator(running)
        os.utime(folder / "config.ini")
        self.assertIn("used in the last 30 minutes", self.emulators()["Busy"].blockers)
        self.assertTrue(folder.exists())

    def test_protects_ini_pointing_to_other_folders_or_unplugged_disks(self) -> None:
        documents = self.write(self.root / "Documents/letter.txt").parent
        self.write(self.home / "Wrong.ini", f"path={documents}\n")
        self.write(self.home / "External.ini", "path=/Volumes/NoSuchDisk/External.avd\n")
        found = self.emulators()
        self.assertTrue(found["Wrong"].blockers and found["External"].blockers)

    def test_image_is_blocked_while_an_emulator_needs_it(self) -> None:
        used, unused = self.add_image("android-36.1/g/arm"), self.add_image("android-9/g/arm")
        self.add_image("android-Baklava/g/arm")
        self.add_emulator("Phone", "android-36.1/g/arm")
        found = self.images()
        self.assertEqual(found["android-36.1/g/arm"].blockers, ["needed by Phone"])
        self.assertEqual([name for name, item in found.items() if item.newest], ["android-36.1/g/arm"])
        android.delete_image(found["android-9/g/arm"])
        self.assertTrue(used.exists() and not unused.exists())

    def test_command_removes_emulator_and_then_its_image(self) -> None:
        image, folder = self.add_image("android-35/g/arm"), self.add_emulator("Old", "android-35/g/arm")
        arguments = ("--emulator", "Old", "--system-image", "android-35/g/arm")
        preview = self.run_clean(*arguments)
        self.assertEqual((preview.returncode, preview.stdout.count("WOULD DELETE")), (0, 2), preview.stdout)
        self.assertTrue(image.exists() and folder.exists())
        alone = self.run_clean("--yes", "--system-image", "android-35/g/arm")
        self.assertIn("needed by Old", alone.stdout)
        self.assertEqual(self.run_clean("--yes", *arguments).returncode, 0)
        self.assertFalse(image.exists() or folder.exists())


if __name__ == "__main__":
    unittest.main()
