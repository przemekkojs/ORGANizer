# Windows Package Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `python tools/build_app.py` produces a working one-folder Windows package of ORGANizer and its ZIP.

**Architecture:** A PyInstaller spec builds a windowed one-folder app that keeps data files at their source-relative paths, so no runtime path code changes. A `--self-test` mode runs the two child processes inside the packaged `.exe` and writes a report.

**Tech Stack:** Python 3.13, PyInstaller 6.14.2, PySide6, the Rust module `organ_engine`.

**Spec:** `docs/superpowers/specs/2026-12-22-windows-package-design.md`

## Global Constraints

- One-folder, windowed (no console), icon `organizer/ui/favicon.ico`. No installer, no single-file.
- Version `0.1.0`, defined once in `organizer/__init__.py`.
- Output: `dist/ORGANizer/` and `dist/ORGANizer-0.1.0-win64.zip`, `LICENSE` next to the `.exe`.
- A missing or stale engine build stops packaging.
- The app process never imports numpy or `organ_engine` (`tests/test_sound_entry.py`).
- Runs against the real app use a temporary `USERPROFILE` and `LOCALAPPDATA`.
- Work on branch `feat/windows-package`, not `main`.

## Review Focus

- Package copied to a path with spaces and Polish letters: it starts and the self-test passes.
- Package run on its own, outside the checkout: nothing resolves to `native/` or the source tree.
- loopMIDI ports missing: the windowed app still starts and shows its status message.
- Child process under `console=False` (`sys.stdout` is `None`): sound and import do not crash on a print or warning.
- Second build while `dist/ORGANizer` is running: a clear "close ORGANizer" message, no half-written ZIP.

---

### Task 1: Version

**Files:** Modify `organizer/__init__.py`, `organizer/ui/about_page.py`; Test `tests/test_version.py`

**Interfaces:** Produces `organizer.__version__: str`; `AboutPage.version_label` (`QLabel#about-version`).

- [ ] Write the test:

```python
def test_about_shows_version(qapp):  # use the repo's existing QApplication fixture
    assert organizer.__version__ == "0.1.0"
    assert AboutPage().version_label.text() == "Version 0.1.0"
```

- [ ] Run `python -m pytest tests/test_version.py` - FAIL.
- [ ] Add `__version__ = "0.1.0"` and the label under the title.
- [ ] Run again - PASS. Commit `feat: application version on the About tab`.

### Task 2: Frozen-safe entry point and self-test

**Files:** Modify `main.py`; Create `organizer/selftest.py`; Test `tests/test_selftest.py`

**Interfaces:** Produces `organizer.selftest.run(report: Path, sample_root: Path, library_root: Path) -> int` (0 = pass). Report is JSON: `{"sound": {"ok", "detail"}, "import": {"ok", "detail"}, "frozen": bool}`. CLI: `ORGANizer.exe --self-test REPORT SAMPLE_ROOT LIBRARY_ROOT`.

- [ ] Tests: `test_main_calls_freeze_support_before_app_import` (run `main.py` source through `ast`: in the `__main__` block `freeze_support()` precedes the import of `organizer.main`, and there is no top-level `organizer` import); `test_self_test_passes_from_source` (marked `slow`, real processes, sample set from `tests.voicelib.builders.make_mini_set`, asserts exit 0 and both `ok`; skips without an engine build or audio output device); `test_self_test_reports_a_bad_sample_root` (exit 1, `import.ok` false, report still written).
- [ ] Run - FAIL.
- [ ] Implement. Sound: `sound_service._SpawnedProcess(SoundSettings())`, pass on `Ready` plus `StreamStatus(open=True)` within 60 s, fail on `Failed`, send `Shutdown`. Import: `import_session._SpawnedWorker()`, `OpenSource` -> `BuildPreview` -> `RunImport` (choices as the preview dialog's defaults) -> `ImportDone` with at least one voice. Never print.
- [ ] `main.py`: `freeze_support()` first, then dispatch `--self-test`, else `organizer.main.main()`, imports inside the `__main__` block.
- [ ] Run `python -m pytest tests/test_selftest.py tests/test_sound_entry.py` - PASS. Commit `feat: frozen-safe entry point with a self-test`.

### Task 3: Spec, build script, verification, docs

**Files:** Create `packaging/organizer.spec`, `tools/build_app.py`; Modify `requirements-dev.txt` (`pyinstaller>=6.14,<7`), `README.md`, `CLAUDE.md`; Test `tests/test_build_app.py`

**Interfaces:** `build_app.main(argv: list[str] | None = None) -> int`; `build_app.write_zip(app_dir: Path, dist: Path, version: str) -> Path`.

- [ ] Tests: `test_stale_engine_stops_the_build` (`build_engine.check` patched to 1: `main` returns 1, PyInstaller not called); `test_zip_name_and_layout` (`ORGANizer-0.1.0-win64.zip`, entries under `ORGANizer/`); `test_locked_dist_reports_and_writes_no_zip` (`PermissionError`: returns 2).
- [ ] Run - FAIL. Implement the script: engine check, `python -m PyInstaller --noconfirm --clean packaging/organizer.spec`, ZIP written to a temporary name then renamed.
- [ ] Spec: entry `main.py`; `pathex` = repo root and `native/organ_engine/build/site`; hidden imports `organ_engine`, `sound.process`, `voicelib.worker_session`, `voicelib.compass.extend`; datas as in the design; `LICENSE` copied beside the `.exe`; exclude `pytest`, `optuna`, `matplotlib`, `librosa`, `tkinter`.
- [ ] Run tests - PASS. Run `python tools/build_app.py` - exit 0, ZIP present. Check `warn-organizer.txt` for missing modules of ours.
- [ ] Copy `dist/ORGANizer` to a scratch path with spaces and Polish letters; with temporary `USERPROFILE`/`LOCALAPPDATA` run `--self-test` - exit 0, `frozen: true`, both `ok`.
- [ ] Start the `.exe` normally with the same environment; screenshot: themed window, icon, About shows 0.1.0, Engine tab RUNNING in synth mode.
- [ ] README section "Build the Windows package" (the command, the output, where user data lives, unpack and run); one command line in `CLAUDE.md`.
- [ ] `python -m pytest` - all pass. Commit `build: Windows package with PyInstaller`.
- [ ] Author confirms by ear that the packaged app plays.
