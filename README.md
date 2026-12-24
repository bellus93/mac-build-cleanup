# mac-build-cleanup

A [Claude Code](https://code.claude.com/docs) skill that frees the disk space mobile development takes on a Mac, without
deleting what you cannot rebuild.

It looks at:

- `build` folders of Flutter, Android/Gradle, Kotlin Multiplatform and Xcode projects
- Xcode DerivedData, including folders of projects that no longer exist
- iOS simulators and their runtimes, with the last-used date
- local Time Machine snapshots, which explain why free space may not grow right after a cleanup

## Install

```
/plugin marketplace add bellus93/mac-build-cleanup
/plugin install mac-build-cleanup@mac-build-cleanup
```

Then ask Claude something like "my Mac is full, what can I delete?". You can name the folder that contains your
projects, wherever it is. If you don't, Claude looks for it or asks.

## How it stays safe

Claude scans, shows you groups with sizes, and deletes only what you approve. The script behind it checks every item
again right before deleting it, and skips it when:

- git tracks files inside the folder, git does not ignore it, or it is not in a git repository
- a running process has files open in it, or something was written there in the last 30 minutes
- it is a source folder that happens to be called `build`
- the simulator is running, or the runtime hosts a running simulator

It always keeps release packages (`.aab`, `.ipa`, `.dmg`, `.pkg`, release `.apk`) and the symbols that decode crash
reports (`.xcarchive`, `mapping.txt`, `debug-info`, native debug symbols). Xcode Archives are never touched.

Deletion is permanent: nothing goes to the Trash.

## Use it without Claude

The script needs only Python 3.9 or later. Replace `~/Projects` with the folder that contains your projects; you can
pass more than one.

```bash
cd skills/mac-build-cleanup/scripts
python3 build_cleanup.py scan ~/Projects
python3 build_cleanup.py clean --build ~/Projects/app/build
python3 build_cleanup.py clean --build ~/Projects/app/build --yes
```

`scan` only reads, and `clean` without `--yes` is a preview. Without a folder, `scan` lists only DerivedData, simulators
and runtimes.

## Limits

- Files opened by other user accounts are not seen.
- Loose `.dSYM` files outside an `.xcarchive` are treated as build output and deleted.
- Emulators and system images of the Android SDK are not covered.

## Tests

```bash
python3 -m unittest discover -s tests
```

## License

[MIT](LICENSE)
