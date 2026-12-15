# Organ Engine Plan 8: Distribution (Frozen App and Installer) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship ORGANizer to Windows 10/11 users who have no Python or Rust: a PyInstaller one-folder build that contains the app, the prebuilt `organ_engine` extension, the two spawned child processes (sound engine, import worker) and the bundled 7-Zip, wrapped in an installer, with a repeatable build script and a smoke test of the frozen build.

**Architecture:** `tools/build_dist.py` runs, in order: the Rust release build (plan 1 `tools/build_engine.py`, which always runs `maturin build --release`), a check of the vendored 7-Zip (plan 9 `tools/vendor_7zip.py --verify`), PyInstaller with a committed spec file `packaging/organizer.spec` (one-folder, windowed), license collection into `THIRD-PARTY-NOTICES.txt`, and the installer compiler. The frozen executable calls `multiprocessing.freeze_support()` first thing in `main.py`, so spawned children (`sound.entry.run`, `voicelib.worker.run`) start correctly under PyInstaller. A `--smoke` mode of the frozen app starts both children headless and exits with a status code, which the build runs as its last step.

**Tech Stack:** PyInstaller 6.x, maturin wheel / `organ_engine` `.pyd` (plan 1), Inno Setup 6 (proposed, see "Decisions for the user"), optional `signtool` from the Windows SDK.

**Spec:** `docs/superpowers/specs/2026-12-15-organ-engine-design.md` (Polish), section 12 (plan 8 "Dystrybucja i instalator (poza rdzeniem)", depends on 4 and 5), section 2 (Rust replaces numba partly for packaging reasons), section 11 (Windows 10, Python 3.11+). Builds on plan 1 (`tools/build_engine.py`, `sound/native.py` `REQUIRED_API_VERSION`, `NativeEngineUnavailable`; numba removed in plan 1 Task 11), plan 5 (the import worker) and plan 9 (`vendor/7zip`, `find_7zip` looks in `<exe dir>/7zip/`). Plans 1-5 must be merged; plan 9 is optional (without it, no 7-Zip is shipped).

## Decisions for the user (must be answered before Task 3 and Task 4)

1. **Installer technology.** Proposed: Inno Setup 6 (free, one script, per-user install without admin rights into `%LOCALAPPDATA%\Programs\ORGANizer`, uninstaller, Start-menu entry). Alternative: WiX/MSI (needed only if the app must be deployed by Group Policy). Or no installer: a zip of the one-folder build.
2. **Code signing.** An unsigned installer and exe trigger Windows SmartScreen ("Windows protected your PC") and sometimes antivirus false positives (PyInstaller bootloaders are often flagged). Options: no signing (document the SmartScreen click-through), a standard OV certificate (cheaper, reputation builds slowly), an EV certificate or a cloud signing service (immediate reputation, yearly cost). The plan has a signing step that is skipped unless `ORGANIZER_SIGN_CERT` (thumbprint) is set; the user decides whether to buy a certificate.
3. **Per-user or per-machine install**, and whether the installer should offer to install loopMIDI (it is a separate third-party product; the proposal is a link on the finish page, not bundling).
4. **Licence of the whole distribution.** The repository is GPL-3.0. Bundled parts: PySide6/Qt (LGPL-3; one-folder keeps the Qt DLLs replaceable, which LGPL expects), python-rtmidi (MIT, with RtMidi), sounddevice/PortAudio (MIT), numpy (BSD; shipped for the import worker), psutil (BSD), 7-Zip (LGPL-2.1+ with the unRAR restriction, plan 9), the Rust crates (`cargo about` or `cargo-license` output). The plan collects the notices; the user confirms that this is acceptable (not legal advice).
5. **Version number and update channel** (manual download page, GitHub Releases, or none).

## Global Constraints

- One-folder build (not one-file): one-file unpacks to `%TEMP%` on every start, which slows the start, breaks the spawned children's imports more easily and is flagged more often by antivirus.
- The frozen app never needs a compiler, Rust, Python or numba at runtime. numba is gone after plan 1; the build fails if `numba` or `llvmlite` is found in the bundle.
- The app process still imports neither numpy nor `organ_engine` (CLAUDE.md invariant); both are collected for the children only. PyInstaller collects by import analysis, so `organ_engine`, numpy and `voicelib` must be listed as hidden imports, because the app imports them only inside the spawn targets.
- Child processes: `multiprocessing.freeze_support()` as the first statement under `if __name__ == "__main__":` in `main.py` (and in `organizer/main.py`'s `main()` entry), so a spawned child of the frozen exe runs its target and never opens a second window.
- User data stays in `~/.organizer` (profiles, library, settings); the installer and uninstaller never touch it.
- Known failures on the base commit (from plan 1): `tests/test_engine_benchmark.py::test_no_loss_at_1000_msgs_per_second_mixed`, `tests/test_engine_benchmark.py::test_keyboard_path_p99_under_2ms`, `tests/test_theme_integration.py::test_full_window_builds_with_stylesheet_applied`.

## Review Focus

1. **A spawned child of the frozen app starts a second GUI or fails to import its target.** Pinned by Task 2 `--smoke` (both children reach `Ready` / answer a request) run by `tools/build_dist.py`.
2. **Missing data files** (themes JSON, QSS, SVG icons, 7-Zip) only show at runtime. Pinned by Task 1 `test_spec_collects_every_data_folder` and the smoke run loading a theme.
3. **numba or a stale `organ_engine` build in the bundle.** Pinned by Task 1 `test_bundle_manifest_rules`, run on the built folder.

---

## File Structure

| File | Change |
|---|---|
| `main.py`, `organizer/main.py` | `freeze_support()`; `--smoke` |
| `organizer/smoke.py` | Create: headless start of the sound engine and the import worker |
| `packaging/organizer.spec` | Create: PyInstaller spec |
| `packaging/installer.iss` | Create: Inno Setup script (after decision 1) |
| `packaging/version.py` | Create: version info resource |
| `tools/build_dist.py` | Create: the whole build |
| `tools/collect_notices.py` | Create: `THIRD-PARTY-NOTICES.txt` |
| `requirements-build.txt` | Create: `pyinstaller==6.*`, `maturin` |
| `tests/test_packaging.py` | Create |
| `README.md`, `CLAUDE.md` | Modify |

---

### Task 1: PyInstaller spec and bundle rules

**Model:** implementer Sonnet 5.5; reviewer Opus 5.5. Packaging configuration; the reviewer checks hidden imports and data collection against the real package layout.

**Files:**
- Create: `packaging/organizer.spec`, `packaging/version.py`, `requirements-build.txt`, `tests/test_packaging.py`

**Interfaces:**
- Produces: the spec builds `dist/ORGANizer/ORGANizer.exe` (windowed, icon from `organizer/assets`), with `datas` for `organizer/themes`, `organizer/styles`, `organizer/assets`; `binaries` for `vendor/7zip/{7z.exe,7z.dll}` into `7zip/` plus `License.txt`/`readme.txt`; `pathex` includes `native/organ_engine/build/site` (plan 1 installs `organ_engine` there, not into site-packages, so PyInstaller cannot find it otherwise; `bundle_problems` catches a miss); `hiddenimports` = `collect_submodules("sound")` + `collect_submodules("voicelib")` (this covers the lazily imported `voicelib.compass`, `voicelib.archives`, `voicelib.pitch` and the spawn targets `sound.entry`, `voicelib.worker`) + `organ_engine`, numpy, `sounddevice` (with its PortAudio DLL via the PyInstaller hook); `excludes` = `numba`, `llvmlite`, `tkinter`, `pytest`.
- Produces: `bundle_problems(dist_dir: Path) -> list[str]` in `tools/build_dist.py`: `numba`/`llvmlite` present, no `organ_engine*.pyd`, `7zip/7z.exe` missing while `vendor/7zip` exists, a theme or QSS folder missing.

- [ ] **Step 1: Write the failing tests** in `tests/test_packaging.py`

```python
def test_spec_collects_every_data_folder()   # parse the spec's datas list; every folder under organizer/ holding *.json/*.qss/*.svg is covered
def test_bundle_manifest_rules(tmp_path)     # bundle_problems on fake trees: clean -> []; numba dir -> problem; no .pyd -> problem
```

- [ ] **Step 2: Run** `python -m pytest tests/test_packaging.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** the spec and `bundle_problems`.
- [ ] **Step 4: Run** `python -m pytest tests/test_packaging.py -v`. Expected: PASS.
- [ ] **Step 5: Commit** `git commit -m "build: PyInstaller one-folder spec and bundle rules"`.

---

### Task 2: Frozen-safe children and the smoke mode

**Model:** implementer Opus 5.5; reviewer Opus 5.5. Multiprocessing under a frozen interpreter is easy to get subtly wrong.

**Files:**
- Create: `organizer/smoke.py`
- Modify: `main.py`, `organizer/main.py`, `sound/process.py` (a `NullAudioBackend` that pulls blocks on a timer, selected by `ORGANIZER_SMOKE_AUDIO=null`; plan 1's process has only the sounddevice backend and test fakes)
- Test: `tests/test_smoke_mode.py`

**Interfaces:**
- Produces: `main.py` and `organizer.main.main()` call `multiprocessing.freeze_support()` before anything else. `ORGANizer.exe --smoke` (and `python -m organizer.main --smoke`) runs `organizer.smoke.run() -> int` without a window: it starts the sound engine through `SoundService`'s process factory with the null audio backend (`ORGANIZER_SMOKE_AUDIO=null`, honoured by `sound.process` only in smoke mode) and waits up to 20 s for `Ready`; starts the import worker and sends `OpenSource` for an empty temp folder, expecting a final reply within 20 s that is either `SourceOpened` with no definition entries or `Failed("source", ...)` (plan 5 does not pin which one an empty folder gives; both prove the worker imported `voicelib` and answers); checks `find_7zip()` when 7-Zip was bundled; checks that `numpy` and `organ_engine` are not in the parent's `sys.modules`; prints one line per check and returns 0 only when all pass.

- [ ] **Step 1: Write the failing test** `test_smoke_mode_passes_from_source` (slow): runs `python -m organizer.main --smoke` in a subprocess and expects exit code 0 and the check lines. (Skips without a built `organ_engine`.)
- [ ] **Step 2: Run** `python -m pytest tests/test_smoke_mode.py -v -m "slow or not slow"`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the same command. Expected: PASS.
- [ ] **Step 5: Commit** `git commit -m "feat: freeze-safe child processes and a --smoke self-check"`.

---

### Task 3: Build script, notices and signing hook

**Model:** implementer Sonnet 5.5; reviewer Sonnet 5.5. A sequential script. Needs decisions 2 and 4.

**Files:**
- Create: `tools/build_dist.py`, `tools/collect_notices.py`
- Modify: `README.md`, `CLAUDE.md`

**Interfaces:**
- Produces: `python tools/build_dist.py [--skip-installer] [--version X.Y.Z]`: (1) `python tools/build_engine.py` (already a release build; no new flag) and `python tools/build_engine.py --check` (API version matches `REQUIRED_API_VERSION`); (2) `tools/vendor_7zip.py --verify` when `vendor/7zip` exists, else a warning that archive import will be unavailable; (3) `pyinstaller packaging/organizer.spec --noconfirm --clean`; (4) `bundle_problems` must be empty; (5) `dist/ORGANizer/ORGANizer.exe --smoke` must exit 0; (6) `tools/collect_notices.py` writes `dist/ORGANizer/THIRD-PARTY-NOTICES.txt` (Python packages from their installed metadata licence files, Rust crates from `cargo about generate` or `cargo license`, 7-Zip `License.txt` verbatim, Qt/PySide6 LGPL text and a note on replacing the Qt DLLs); (7) when `ORGANIZER_SIGN_CERT` is set, `signtool sign /sha1 <thumbprint> /fd sha256 /tr <timestamp url> /td sha256` on `ORGANizer.exe` and later on the installer; (8) the installer (Task 4) unless `--skip-installer`.

- [ ] **Step 1:** Write a test for `collect_notices` on a fake site-packages tree (`tests/test_packaging.py::test_notices_include_every_distribution`); run it and confirm it fails.
- [ ] **Step 2:** Implement both tools; run the test (PASS).
- [ ] **Step 3:** Run `python tools/build_dist.py --skip-installer` on the developer machine; it must finish with the smoke checks passing. Write the bundle size and the build time in the task report.
- [ ] **Step 4:** Docs: `README.md` "Building a release", `CLAUDE.md` commands. Commit `git commit -m "build: release build script, notices and optional signing"`.

---

### Task 4: Installer (after decision 1)

**Model:** implementer Sonnet 5.5; reviewer Haiku 5.5. A declarative script.

**Files:**
- Create: `packaging/installer.iss` (Inno Setup; or the WiX equivalent if the user chose MSI)

- [ ] **Step 1:** Write the script: per-user install by default (`PrivilegesRequired=lowest`), app folder from `dist/ORGANizer`, Start-menu shortcut, optional desktop shortcut, uninstaller that leaves `~/.organizer`, finish page with a link to loopMIDI's website and the README section on ports, the version from `--version`.
- [ ] **Step 2:** `tools/build_dist.py` calls `ISCC.exe packaging/installer.iss /DAppVersion=<v>` (path from `ORGANIZER_ISCC` or the default install folder) and signs the result when signing is configured.
- [ ] **Step 3:** Build, install on the developer machine into a fresh user folder, run the app, uninstall; check that `~/.organizer` is untouched. Commit `git commit -m "build: Windows installer"`.

---

### Task 5: Clean-machine check with the user

**Model:** the controller session (Opus 5.5) with the user.

- [ ] **Step 1:** Ask the user to install the built installer on a machine (or a fresh Windows user account or VM) without Python, Rust or 7-Zip. Checklist: install without admin rights; first start time; SmartScreen or antivirus warnings (exact text); the Engine tab plays the synth; Create from samples works from the installed Hauptwerk folder; archive import works (when 7-Zip is bundled); closing leaves no stray `ORGANizer.exe` processes (Task Manager); uninstall works and keeps `~/.organizer`.
- [ ] **Step 2:** Record the answers in the task report; open follow-up tasks for anything that failed.

---

## Execution models

- **Controller session:** Opus 5.5. It must get decisions 1-5 from the user before Tasks 3-4 and runs Task 5 with the user.
- **Per task:** see each task's **Model:** line.
- **Final whole-branch review:** Sonnet 5.5 (configuration and scripts; the risky runtime part, Task 2, already has an Opus review).

## Interfaces for later plans

- None. Later engine work must keep `bundle_problems` and `--smoke` passing, and add any new spawned target or data folder to `packaging/organizer.spec` and to the smoke checks.
