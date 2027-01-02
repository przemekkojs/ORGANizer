# Harmonizer tab Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Harmonizer tab: melody on the Solo keyboard, chords added on a Chords keyboard and bass on a Bass keyboard, live.

**Architecture:** The MIDI driver asks an app-supplied "accompanist" after every key of the Solo channel and keeps the returned notes as held keys in its `NoteHoldTracker`, so couplers, transposer, note taps, host and recorder treat them as pressed keys. A small app service wraps `harmonizer.session.Harmonizer`; the tab and Console drive that service.

**Tech Stack:** Python 3.11, PySide6, pytest. No Rust change.

**Spec:** `docs/superpowers/specs/2027-01-02-harmonizer-tab-design.md`

## Global Constraints

- `midi/` imports neither `harmonizer` nor Qt; `harmonizer/` stays standard library only.
- UI text is English; `SafeComboBox` only; theme colours only; no `QMessageBox`.
- Feature `harmonizer`: on in `full`, off in `lite` and `standard`; read `edition.HARMONIZER` at call time; every edition passes `tests/test_stage.py` and `tests/test_stage_import.py`. Never drop stored harmonizer settings in an edition without it.
- `ProfileStore.VERSION` 17; `harmonizer` saved only when set.
- Work on branch `feature/harmonizer-tab` in `.claude/worktrees/harmonizer-tab`; build the engine there first. Stage only named files.
- Every pytest run logs to `build/test.log` with `python -m tools.dev.test_progress`; full runs ignore `tests/voicelib/test_real_sets.py` and `tests/sound/test_sampler_real_sets.py`.
- The user manual is not updated.

## Review Focus

- A Solo key's device is unplugged or MIDI rescanned while a chord sounds: nothing hangs (Tasks 1, 2).
- The organist holds on Chords or Bass a note the accompaniment also plays: releasing one keeps the other sounding (Task 1).
- Two keyboards that share a device share a channel: switching on is refused, not fed back (Task 2).
- The transposer is moved while a chord sounds: melody and accompaniment move together, transposed once (Task 1).
- The algorithm raises or is slow: the melody still sounds and the input thread survives; a fast run of notes leaves no hung note (Tasks 1, 2).

---

### Task 1: Accompaniment keys in the driver

**Files:** Modify `midi/couplers.py`, `midi/driver.py`. Test `tests/test_accompanist.py`.

**Interfaces (Produces):**
- `MidiDriver.set_accompanist(channel: int | None, accompanist: Callable[[int | None, bool], Iterable[tuple[int, int]] | None] | None) -> None` (channel 1..16).
- The accompanist gets `(note, on)` for every physical key of `channel`, note untransposed; `(None, False)` means every key of that channel is gone. It returns the whole wanted set of `(channel, note)`, or `None` = leave as it is.
- `set_accompanist(None, None)` releases every accompaniment key.

- [ ] **Step 1: Failing tests** with the fakes of `tests/test_router.py` / the coupler tests: a driver with couplers, three channels, a recorded virtual output. Assert:
  - press on Solo emits Note On of the returned notes after the melody's; release with `set()` emits their Note Offs;
  - a note kept between two chords gets neither Off nor On;
  - a manual press of the same (channel, note) on Chords survives the accompaniment's release, and the reverse;
  - a Chords→Bass coupler applies to accompaniment notes; a coupler into Solo never calls the accompanist;
  - `set_transpose(2)` while held: every output moves by 2, the accompanist is not called and its notes are not shifted twice;
  - `unregister_device` of the Solo device and `stop()` release the accompaniment and call `(None, False)`;
  - an accompanist that raises leaves the melody sounding and the next key working.
- [ ] **Step 2:** Run; expect `AttributeError: set_accompanist`.
- [ ] **Step 3:** Implement. Accompaniment keys are presses `("\0harmony", channel, note)` that `_key_notes` returns as they are, like `sostenuto.HELD`. The call sits in `couple_message` after the ordinary press or release, under the lock, for keys whose `_key_notes` name the Solo channel; diff the returned set against the held accompaniment keys (release first, then press, velocity of the Solo key).
- [ ] **Step 4:** New tests and `tests/ -k "coupler or router or sostenuto or transpose or zone or driver"` pass.
- [ ] **Step 5:** Commit `feat(midi): accompaniment keys`.

### Task 2: Settings and the accompaniment service

**Files:** Create `organizer/models/harmonizer_settings.py`, `organizer/services/accompaniment.py`. Modify `organizer/models/organ_objects.py` (`OrganState.harmonizer`, to/from dict), `organizer/services/profile_store.py` (VERSION 17), `organizer/services/profile_validation.py`, `organizer/services/organ_service.py`, `organizer/services/midi_service.py`. Test `tests/test_accompaniment.py`.

**Interfaces:**
- Consumes: Task 1; `harmonizer.session.Harmonizer(Key(tonic, mode))` with `press`, `release`, `end_phrase`, `reset`; `Chord.bass`, `Chord.inner`.
- Produces:
  - `HarmonizerSettings(solo: str = "", chords: str = "", bass: str = "", tonic: int = 0, mode: str = "major")` (keyboard ids; `tonic` 0..11, `mode` "major"|"minor"; anything else reads as the default).
  - `OrganService.set_harmonizer(**changes) -> None` (model-only, deferred save like `set_voice_width`).
  - `Accompaniment(organ_service, midi_service)`: `enabled: bool`, `problem() -> str | None` (why it cannot be enabled: "Choose three keyboards", "The keyboards must be on different channels"), `set_enabled(on) -> bool`, `end_phrase()`, `sync()` (re-reads settings; switches off when `problem()`), `reset()` (release, forget history).
  - `MidiService.accompaniment`.

- [ ] **Step 1: Failing tests:** round trip of the settings and defaults for junk; not written when default; `problem()` for a missing keyboard, the same keyboard twice, and two keyboards on one device; enabled: a Solo press sends `Chord.inner` to the Chords channel and `Chord.bass` to the Bass channel; disabled: nothing; disable, Panic keyboards, Panic registers, `note_inputs_reset` and profile switch leave no note on; profile load leaves it off; changing the key resets the session; a `harmonize` that raises is logged and the melody sounds.
- [ ] **Step 2:** Run; expect `ModuleNotFoundError`.
- [ ] **Step 3:** Implement. `harmonizer` is imported inside `Accompaniment` only when `edition.HARMONIZER`.
- [ ] **Step 4:** New tests and the profile-store tests pass (update version expectations 16 → 17 and list them in the commit).
- [ ] **Step 5:** Commit `feat(app): harmonizer accompaniment service`.

### Task 3: The tab, the Console buttons, the MIDI piston

**Files:** Create `organizer/ui/panels/harmonizer_panel.py`. Modify `organizer/ui/render_scope.py` (`Panel.HARMONIZER`, tab "Harmonizer"), `organizer/ui/main_window.py` (tab before Console, `_refresh_non_ui` calls `accompaniment.sync()`), `organizer/ui/panels/record_controls.py` (row `console-aids`), `organizer/models/organ_objects.py` (`is_button_control`) and every place that handles `random_control_id()`. Test `tests/test_harmonizer_panel.py`.

**Interfaces:**
- Consumes: `Accompaniment`, `OrganService.set_harmonizer`.
- Produces: widgets `harmonizer-enabled` (QCheckBox), `harmonizer-solo`/`-chords`/`-bass`/`-key`/`-mode` (SafeComboBox), `harmonizer-phrase` (QPushButton), `harmonizer-problem` (QLabel), `console-harmonizer` (checkable), `console-harmonizer-phrase`; control id `midi_control_id("harmonizer", "phrase")`, label "Harmonizer: End of phrase".

- [ ] **Step 1: Failing tests:** combos list the keyboards and "(none)" and write the settings; the checkbox is disabled with the problem text shown until three valid keyboards; tab and Console switches stay in step; removing a chosen keyboard switches off and shows the problem; the End of phrase button and an assigned Note On both call `end_phrase` once, a Note Off does not; no tab and no Console buttons when `edition.HARMONIZER` is False.
- [ ] **Step 2:** Run; expect failures on the missing tab.
- [ ] **Step 3:** Implement, following `engine_panel.py` for widgets built once and synced, and `voices_panel._make_midi_assignable` for the phrase button.
- [ ] **Step 4:** New tests, `test_refresh_scopes.py`, `test_safe_inputs.py`, `test_dialogs.py` and the Console tests pass.
- [ ] **Step 5:** Commit `feat(ui): harmonizer tab and console buttons`.

### Task 4: Edition, packaging, notes

**Files:** Modify `edition/__init__.py` (`HARMONIZER = True`), `packaging/editions.toml`, `tools/editions.py` (`FEATURES`, `--no-harmonizer`), `tools/build_app.py`, `tools/stage.py` (`COPIED` gets `harmonizer`; excluded without the feature: `harmonizer`, `organizer/services/accompaniment.py`, `organizer/ui/panels/harmonizer_panel.py`), `packaging/organizer.spec` (datas `harmonizer/tables`), `CLAUDE.md`, `harmonizer/README.md`. Test `tests/test_stage.py`, `tests/test_stage_import.py`, `tests/test_editions.py`.

- [ ] **Step 1: Failing tests:** `full` has the feature and ships `harmonizer/tables/major.json` and `minor.json`; `lite` and `standard` ship no `harmonizer` and still open; stored settings survive a save in an edition without it.
- [ ] **Step 2:** Run; expect failures.
- [ ] **Step 3:** Implement; say in `CLAUDE.md` that the app now uses `harmonizer/` and how.
- [ ] **Step 4:** Full test run green.
- [ ] **Step 5:** Commit `feat(edition): harmonizer in the full edition`.
