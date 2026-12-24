---
name: mac-build-cleanup
description: Safely free disk space taken by mobile development on a Mac - Flutter, Android/Gradle, Kotlin Multiplatform and Xcode build folders, Xcode DerivedData, unused iOS simulators and runtimes, old Android emulators (AVDs) and system images. Use whenever the user says their Mac or disk is full, asks to clean up after a build, shows large .apk, .app, .framework or build files, asks what is eating space on a development Mac, wants to remove DerivedData, old simulators or Android emulators, or asks where the space went after deleting files, even if they never say "clean" or name this skill. Keeps release packages and crash symbols, protects builds in use, and deletes only after the user approves a list with sizes. Not for photos, documents, app uninstalling, or cleaning up code.
compatibility: macOS with Python 3.9 or later. Xcode is needed only for simulators.
---

# Mac build cleanup

Build output is easy to recreate, but it sits next to things that are not: signed packages, the symbols that decode
crash reports, source folders that happen to be called `build`, and app data inside simulators and emulators. The
bundled script tells them apart and refuses to touch what it cannot prove safe. Your part is to choose sensible
candidates, explain the consequences, and get the user's approval.

`SKILL_DIR` below is the folder that contains this file.

## 1. Scan

```bash
python3 "SKILL_DIR/scripts/build_cleanup.py" scan PROJECTS_FOLDER
```

The scan only reads. If the user named a folder, pass exactly that one: `./Projects` means the one in the current
directory, not a folder with the same name in the home. If nothing is found there, say so before you look elsewhere,
because the user would otherwise approve deletions in projects they did not mean.

If they named none, pass the folders where they keep projects. Look for `pubspec.yaml`, `settings.gradle*` or
`*.xcodeproj` in the usual places, or ask. Avoid the whole home folder, which is slow and full of unrelated files. Large
project folders take a minute or two. Add `--json` if you want to process the result.

DerivedData, simulators, runtimes, Android emulators, system images and Time Machine snapshots are always included, so
leave the folder out when the user asks only about those.

## 2. Choose candidates

Leave out every item marked `BLOCKED`. The reason is printed, and it usually means that another process or session is
using the item, or that git tracks files inside it.

- **Build folders:** good candidates, largest first. The next build is slower, nothing else is lost. The `keeps` line
  shows what stays. A folder outside git is blocked because nothing proves it is generated: look inside, and pass
  `--allow-no-git` only if the user agrees.
- **DerivedData:** start with `project missing`, whose project no longer exists. `disk not mounted` is not the same
  thing: the project is on an unplugged drive. Folders of active projects are still only caches.
- **Simulators:** `UNAVAILABLE` ones cannot start and are safe to remove. For the others, use the last-used date. Unlike
  builds, a simulator holds app data, logins and test accounts that nothing can recreate, so say that.
- **Runtimes:** `NEWEST` compares version numbers only. Check the device count before you call the previous one old: a
  new minor release may host a single device while all the others still run on the version before it. Removing a runtime
  means downloading several GB to get it back.
- **Android emulators:** use the last-used date, and warn about lost app data as for simulators. `CANNOT START` means
  that the system image was removed: the emulator is useless until that image is downloaded again, but its data is still
  there. `LEFTOVER` folders have no settings file, so Android Studio does not even show them.
- **Android system images:** an image is blocked while an emulator needs it. To remove both, pass the emulator and the
  image in the same command. Unused images hold no user data and can be downloaded again from Android Studio.
- **Xcode Archives** (`~/Library/Developer/Xcode/Archives`) are not scanned. They hold the symbols of versions that are
  already in the stores, so leave them alone unless the user brings them up.

## 3. Ask

Show the candidates in groups, each with its size, what is lost and what is kept, and let the user pick groups. Say that
deletion is permanent and does not go through the Trash. Ask even when the user opened with "delete everything": they
have not seen the list yet, and simulator data and runtimes are rarely what they had in mind.

One case needs no question: the user has already told you to clean up after builds, and the build is one you launched in
this session. Then clean only that project's `build` and DerivedData folders.

## 4. Preview, then delete

```bash
python3 "SKILL_DIR/scripts/build_cleanup.py" clean --build PATH --derived-data PATH --simulator UDID --runtime ID \
  --emulator NAME --system-image ID
```

Use only the options you need, and repeat one for more items. Without `--yes` this prints a preview. If it matches what
the user approved, run the same command with `--yes`. Every item is checked again right before deletion, because a build
may have started since the scan, so `SKIPPED` lines are normal: report them and don't work around them with `rm`.

A simulator that is running is always skipped. If the user wants it gone, they should first confirm that no other tool
or session is using it; then shut it down with `xcrun simctl shutdown UDID` and repeat. The same goes for an Android
emulator, which the user can close from its own window.

## 5. Report

Give the free space before and after, what was deleted per group, and what was skipped and why.

If free space barely moved, local Time Machine snapshots are the usual reason: they keep deleted blocks until macOS
drops them, normally within a day. Say this plainly, so the user doesn't think that the cleanup failed. To get the space
at once they can run `tmutil deletelocalsnapshots /System/Volumes/Data`, which also removes their local restore points.
Backups on an external disk are not affected. Leave that choice to them.

If the disk keeps filling up, offer to add a rule to the user's CLAUDE.md that asks for a cleanup after each build.
Write it only if they accept.
