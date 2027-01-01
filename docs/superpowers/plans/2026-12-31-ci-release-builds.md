# Release Builds in GitHub Actions Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A `v*` tag builds Windows, macOS and Linux packages and drafts a GitHub release; a button builds the same packages from any branch.

**Architecture:** `tools/build_app.py` and `packaging/organizer.spec` learn the three systems; `organizer/selftest.py` gets a switch for machines without audio; one workflow runs both on a runner matrix.

**Tech Stack:** GitHub Actions, PyInstaller 6, maturin/Rust, Python 3.13.

**Spec:** [docs/superpowers/specs/2026-12-31-ci-release-builds-design.md](../specs/2026-12-31-ci-release-builds-design.md)

## Global Constraints

- Edition `full` only. Runners: `windows-latest`, `macos-latest` (Apple Silicon), `ubuntu-22.04`.
- Windows behaviour, the Windows ZIP name and layout, and `tools/release.ps1` stay unchanged.
- No signing or notarization in CI. The release is a **draft**. The user manual is not touched.
- Work on branch `ci/release-builds`. Run only the tests named here; no full suite.

## Review Focus

- A tag that differs from `__version__`: the run fails instead of publishing misnamed packages (Task 4).
- A Linux tester without PortAudio installed: the app still has sound (Tasks 2 and 4).
- Unpacking on macOS/Linux: the program stays executable (Tasks 1 and 4).
- Re-running a tag's workflow when the release exists: files are replaced, not an error (Task 4).
- A Mac tester's first start of a downloaded, unsigned app: the documented steps get past Gatekeeper (Task 5, tester only).

---

### Task 1: Archives per system

**Files:** Modify `tools/build_app.py`, `tests/test_build_app.py`.

**Interfaces — Produces:**
- `platform_tag(system: str = sys.platform, machine: str = platform.machine()) -> str`: `win32` → `"win64"`, `darwin` → `"macos-" + machine.lower()`, else `"linux-" + machine.lower()`.
- `write_archive(app_dir: Path, dist: Path, version: str, label: str = "", tag: str | None = None) -> Path`, replacing `write_zip`. `tag` `None` = `platform_tag()`. Name `ORGANizer-{version}[-{label}]-{tag}` + `.zip` for `win64`, `.tar.gz` otherwise (`tarfile`, symlinks and modes kept). Written to a `.tmp` first.
- `main` archives `dist/ORGANizer.app` when `sys.platform == "darwin"`, else `dist/ORGANizer`; `clear_app_dir` uses the executable name without `.exe` off Windows and removes the `.app` too.

- [ ] **Step 1: Failing tests**

```python
@pytest.mark.parametrize("system, machine, tag", [
    ("win32", "AMD64", "win64"), ("darwin", "arm64", "macos-arm64"),
    ("linux", "x86_64", "linux-x86_64")])
def test_platform_tag(system, machine, tag):
    assert build_app.platform_tag(system, machine) == tag

def test_a_unix_archive_keeps_the_execute_bit(tmp_path):
    app = tmp_path / "ORGANizer"
    app.mkdir()
    (app / "ORGANizer").write_bytes(b"x")
    (app / "ORGANizer").chmod(0o755)
    archive = build_app.write_archive(app, tmp_path, "1.2.3", tag="linux-x86_64")
    assert archive.name == "ORGANizer-1.2.3-linux-x86_64.tar.gz"
    with tarfile.open(archive) as opened:
        member = opened.getmember("ORGANizer/ORGANizer")
    assert member.mode & 0o111 or sys.platform == "win32"  # Windows has no bit to keep
```

Also point the signing test's `write_zip` patch at `write_archive`, and make the two tests that expect the Windows layout patch `build_app.sys.platform` to `"win32"` so they pass on any system.

- [ ] **Step 2:** `python -m pytest tests/test_build_app.py -q` → the new tests FAIL (no `platform_tag`).
- [ ] **Step 3:** Implement; update the module docstring.
- [ ] **Step 4:** `python -m pytest tests/test_build_app.py tests/test_release_script.py -q` → PASS.
- [ ] **Step 5:** Commit `feat: package archives for macOS and Linux`.

### Task 2: macOS bundle and Linux PortAudio in the spec

**Files:** Modify `packaging/organizer.spec`, `requirements-dev.txt`; create `packaging/rthook_portaudio.py`, `tests/test_package_spec.py`.

**Interfaces — Produces:** on `darwin` a `BUNDLE` named `ORGANizer.app` (icon = the existing `favicon.ico`, `bundle_identifier="io.github.przemekkojs.organizer"`, `NSHighResolutionCapable`), LICENSE still shipped; on `linux` `libportaudio.so.2` in `binaries` and the runtime hook.

- [ ] **Step 1: Failing test.** Run the spec with stubs for `Analysis`, `PYZ`, `EXE`, `COLLECT`, `BUNDLE` (recording their arguments) through `runpy.run_path(spec, init_globals={"SPECPATH": ..., "DISTPATH": str(tmp_path), ...})`, with `sys.platform` patched and `ctypes.util.find_library` returning a fake path:
  - `test_only_macos_makes_a_bundle`: `BUNDLE` called once on `darwin`, never on `win32` / `linux`.
  - `test_linux_ships_portaudio`: on `linux` a `binaries` entry ends with `libportaudio.so.2` and `runtime_hooks` names `rthook_portaudio.py`; both absent on `win32`.
  - `test_linux_without_portaudio_stops_the_build`: not found → `SystemExit` naming `libportaudio2`.
- [ ] **Step 2:** `python -m pytest tests/test_package_spec.py -q` → FAIL.
- [ ] **Step 3:** Implement. `find_library` gives a soname, so locate the file with `ldconfig -p` (helper in the spec, patchable through `subprocess.check_output`; adjust the test's fake accordingly). The hook wraps `ctypes.util.find_library` so that `"portaudio"` returns `os.path.join(sys._MEIPASS, "libportaudio.so.2")`. Add `pillow; sys_platform == "darwin"` to `requirements-dev.txt` (icon conversion).
- [ ] **Step 4:** `python -m pytest tests/test_package_spec.py tests/test_stage.py tests/test_stage_import.py -q` → PASS.
- [ ] **Step 5:** Commit `feat: macOS app bundle and bundled PortAudio on Linux`.

### Task 3: Self-test without an audio device

**Files:** Modify `organizer/selftest.py`, `tests/test_selftest.py`.

**Interfaces — Produces:** `selftest.NO_AUDIO_ENV = "ORGANIZER_SELF_TEST_NO_AUDIO"`. Only the value `"1"` makes `_check_sound` accept `StreamStatus(open=False)` and return `"engine ready, no audio stream (<error>)"`. `Failed` stays a failure.

- [ ] **Step 1: Failing tests.** Patch `organizer.services.sound_service._SpawnedProcess` with a fake that yields `protocol.Ready` then a closed `StreamStatus(error="no device")`:
  - `test_closed_stream_fails_by_default`: `_check_sound()` raises `RuntimeError` matching `no device`.
  - `test_ci_switch_accepts_a_closed_stream`: env `"1"` → result contains `no audio stream`.
  - `test_ci_switch_still_fails_on_a_dead_engine`: env `"1"`, fake yields `protocol.Failed` → `RuntimeError`.
- [ ] **Step 2:** `python -m pytest tests/test_selftest.py -q -m "not slow"` → the switch test FAILS.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Same command → PASS.
- [ ] **Step 5:** Commit `feat: a self-test switch for machines without audio`.

### Task 4: The workflow

**Files:** Create `.github/workflows/release.yml`, `tests/test_release_workflow.py`.

**Interfaces — Consumes:** archive names of Task 1, `ORGANIZER_SELF_TEST_NO_AUDIO` of Task 3.

- [ ] **Step 1: Failing test** (text checks, no YAML dependency): the file contains `tags: ["v*"]`, `workflow_dispatch`, `windows-latest`, `macos-latest`, `ubuntu-22.04`, `--edition full`, `ORGANIZER_SELF_TEST_NO_AUDIO`, `--draft`, `--clobber`, `__version__`.
- [ ] **Step 2:** `python -m pytest tests/test_release_workflow.py -q` → FAIL.
- [ ] **Step 3:** Write the workflow.
  - Job `build`, matrix of the three runners, `fail-fast: false`, Python 3.13.
  - On a tag: fail unless the tag equals `v` + `__version__`.
  - Linux `apt-get install`: `libportaudio2 libegl1 libgl1 libxkbcommon-x11-0 libxcb-cursor0`.
  - `pip install -r requirements-dev.txt`, `python tools/build_app.py --edition full`.
  - Make the set: `python -c "from tests.voicelib.builders import make_mini_set; make_mini_set('build/release-check/set')"`.
  - On Linux, `apt-get remove libportaudio2` before the check (proves the bundled copy loads).
  - **Unpack the archive** into a fresh folder and run `--self-test report.json <set> <lib>` from it with the env set to `1` and `QT_QPA_PLATFORM=offscreen`; print the report even on failure. macOS executable: `ORGANizer.app/Contents/MacOS/ORGANizer`; on Windows wait for the process (`Start-Process -Wait -PassThru`) and use its exit code.
  - Upload the archive as an artifact.
  - Job `release`: `needs: build`, `if: github.event_name == 'push'`, `permissions: contents: write`; `gh release create "$GITHUB_REF_NAME" --draft --generate-notes`, or `gh release upload --clobber` when it exists.
- [ ] **Step 4:** Test → PASS.
- [ ] **Step 5:** Commit `ci: build release packages on three systems`.

### Task 5: First runs and tester notes

**Files:** Modify `README.md`, `docs/guides/development.md`, `.github/workflows/release.yml`; whatever the runs show to be Windows-only.

- [ ] **Step 1:** Add `branches: [ci/release-builds]` under `push` temporarily (the manual button exists only once the file is on `main`).
- [ ] **Step 2:** **Ask the owner before pushing.** Then `git push -u origin ci/release-builds`; watch with `gh run watch`.
- [ ] **Step 3:** For each failure read `gh run view --log-failed`, use superpowers:systematic-debugging, add a test where the fault is in Python or Rust, commit, ask before the next push unless the owner allowed further pushes. Done when all three builds are green.
- [ ] **Step 4:** Remove the temporary trigger.
- [ ] **Step 5:** Document. README: download per system; macOS (Apple Silicon only): unpack, open once, then System Settings > Privacy & Security > "Open Anyway"; Linux x86_64: `tar -xzf`, run `ORGANizer/ORGANizer`; macOS/Linux play the built-in engine only for now. Change "for Windows" accordingly. `development.md`: tag flow, test build button, replacing the Windows ZIP with a signed one, `release.ps1` no longer needs the ZIP attached by hand.
- [ ] **Step 6:** Commit `docs: testing on macOS and Linux`.

A green run does not prove sound or MIDI on macOS/Linux; only a tester can.
