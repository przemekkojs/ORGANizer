# Windows package (PyInstaller) - design

## Intent

Run ORGANizer on Windows without installing Python or Rust. For now the package
is only for the author; later it is meant for normal distribution, so nothing
here should have to be undone to add an installer.

## Goals

- One command builds the package: `python tools/build_app.py`, documented in `README.md`.
- The packaged app starts, plays sound and runs the sample-set import worker on this machine.
- Output: `dist/ORGANizer/` (program folder) and `dist/ORGANizer-<version>-win64.zip`.

## Non-goals

Installer, code signing, auto-update, single-file `.exe`, bundling loopMIDI or
Hauptwerk, other operating systems.

## Approaches

1. **Folder in a ZIP (chosen).** Fast start, contents easy to inspect; the user
   unpacks it and makes a shortcut.
2. Folder plus Inno Setup installer. Start menu entry and uninstall; one more
   tool and script to maintain. Can be added later on top of 1.
3. Single `.exe`. Easy to send; unpacks on every start (slower) and triggers
   antivirus false positives more often.

## Design

- `packaging/organizer.spec`: one-folder, windowed (no console), icon
  `organizer/ui/favicon.ico`. Data files keep their relative paths:
  `organizer/themes`, `organizer/styles`, `organizer/assets`,
  `organizer/ui/favicon.ico`, plus `LICENSE` next to the `.exe`.
- `organ_engine` is taken from `native/organ_engine/build/site` (spec `pathex`
  and hidden import). `sound/native.py` already falls back to a plain import
  when that folder is absent.
- `tools/build_app.py` refuses to package a missing or stale engine
  (`build_engine.py --check`), runs PyInstaller, then writes the ZIP.
  `source_hash()` is not called by the running app, so no crate sources ship.
- `main.py` calls `multiprocessing.freeze_support()` before importing the app,
  so the sound and import child processes do not load Qt.
- Version `0.1.0` in `organizer/__init__.py`, shown on the About tab and used in
  the ZIP name.
- `pyinstaller` is added to `requirements-dev.txt`.
- User data stays where it is (`~/.organizer`, `%LOCALAPPDATA%\ORGANizer`);
  replacing the program folder updates the app.

## Verification

- Existing tests pass.
- The packaged `.exe`, run with a temporary user folder: window and themes load,
  the sound engine reaches RUNNING, an import preview and import of a small
  generated sample set finish.
- The author confirms by ear that sound plays.

## Before wider distribution (not now)

Installer, code signing, a GPL-3 source offer with the release, third-party
licence notices, and real text on the About tab (currently placeholder).

## Left to the builder

PyInstaller excludes and hook details, ZIP layout.
