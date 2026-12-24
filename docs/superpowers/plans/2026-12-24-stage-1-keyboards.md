# Stage 1: MIDI Keyboards Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Manuals by MIDI channel on one port, keyboard splits, several inputs per manual.

**Architecture:** A Qt-free zone table in `midi/` decides which logical channels a note goes to; couplers move from device keys to logical channels. The app builds the table from the keyboards.

**Tech Stack:** Python 3.11, PySide6, pytest with `tests/fakes.py`.

**Spec:** `docs/superpowers/specs/2026-12-24-stage-1-keyboards-design.md`

**Depends on:** project 0 MIDI types (its message filter runs before the zones). **Estimate:** 1.5–2.5 h.

## Global Constraints

- Defaults (Any, 0, 127, 0) keep today's behaviour byte for byte; new fields are saved only when not default.
- `midi/` stays Qt-free; channels 12–15 stay reserved.
- Take the next free `ProfileStore.VERSION` at merge time.

## Review Focus

1. A key held while its inputs are edited: no stuck note. (Task 1)
2. Two inputs of one keyboard overlapping: the note sounds once. (Task 1)
3. Note Off after a coupler change on a split device releases the right keyboard. (Task 2)
4. A transposed note outside 0..127 is dropped, not wrapped. (Task 1)
5. A device removed from the system keeps its inputs in the profile. (Task 3)

---

### Task 1: Zone routing

**Files:** Create `midi/zones.py`, `tests/test_zones.py`. Modify `midi/driver.py`, `midi/couplers.py`.

**Produces:** `InputZone(device_id: str, channel: int | None, low: int, high: int, transpose: int, target: int)` (channel and target 1–16); `targets(zones, device_id, message) -> list[tuple[int, int]]` (target, note), duplicates removed; `MidiDriver.set_input_zones(zones: Iterable[InputZone])`.

- [ ] **Step 1:** Failing tests: `test_channel_picks_the_keyboard` (channel 1 → target 1, channel 2 → target 2); `test_split_point` (note 59 → pedal target, 60 → manual); `test_overlap_layers`; `test_same_target_twice_sounds_once`; `test_transpose_out_of_range_is_dropped`; `test_device_without_zones_maps_as_before`; `test_changing_zones_releases_held_notes` (Note On, `set_input_zones([])`, the virtual output received Note Off).
- [ ] **Step 2:** `python -m pytest tests/test_zones.py -v` → FAIL.
- [ ] **Step 3:** Implement. Held notes are counted through the existing `_note_holds`; changing zones uses the same retarget path as couplers. The note tap reports the target channel.
- [ ] **Step 4:** `python -m pytest tests/test_zones.py tests/test_driver.py tests/test_driver_tap.py -q` → PASS. Commit `feat: route notes by input zone`.

### Task 2: Couplers keyed by logical channel

**Files:** Modify `midi/couplers.py`, `midi/driver.py`, `organizer/services/midi_components/organ_output.py` (`_apply_couplers`); test `tests/test_driver.py`.

**Produces:** `MidiDriver.set_keyboard_couplers(routes: Iterable[tuple[int, int, int]])` as (output channel, input channel, semitones), same direction as `set_channel_couplers`, which stays for the library API.

- [ ] **Step 1:** Failing tests: `test_coupler_between_two_zones_of_one_device`; `test_note_off_after_coupler_change`; the existing coupler tests run unchanged.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement; `_apply_couplers` passes keyboard channels. **Step 4:** `python -m pytest tests -q -k coupler` → PASS. Commit.

### Task 3: Keyboard model and service

**Files:** Modify `organizer/models/organ_objects.py`, `serialization.py`, `organ_components/keyboards.py`, `midi_components/channels.py`, `midi_components/endpoints.py` (register extra input devices), `organizer/services/profile_store.py`; test `tests/test_keyboard_inputs.py`.

**Produces:** `KeyboardInput(device_id: str, channel: int | None = None, low: int = 0, high: int = 127, transpose: int = 0)`; `OrganKeyboard.inputs: list[KeyboardInput]` (empty = default single input); `OrganService.set_keyboard_inputs(keyboard_id, inputs)` (ValueError on low > high, unassigned device, a Combinations device).

- [ ] **Step 1:** Failing tests: `test_round_trip`, `test_default_is_not_saved`, `test_split_keyboards_get_distinct_channels`, `test_legacy_shared_device_keeps_one_channel`, `test_zones_built_from_keyboards`, `test_missing_device_keeps_inputs`.
- [ ] **Step 2:** `python -m pytest tests/test_keyboard_inputs.py -v` → FAIL. **Step 3:** Implement; `OrganOutput` calls `set_input_zones` beside the couplers. **Step 4:** `python -m pytest -q` → PASS. Commit.

### Task 4: Inputs dialog

**Files:** Create `organizer/ui/dialogs/keyboard_inputs_dialog.py`, `tests/test_keyboard_inputs_dialog.py`; modify `ui/panels/keyboards_panel.py`.

**Produces:** `KeyboardInputsDialog(keyboard, organ_service, midi_service, parent)`, `result_inputs() -> list[KeyboardInput]`; button `keyboard-inputs` on the card.

- [ ] **Step 1:** Failing tests: add and remove a row; Learn fills device, channel, low, high from three fake presses; low > high disables OK; the card shows "2 inputs".
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement with `BaseDialog` and safe inputs; Learn uses `DeviceScanner` with kind `"note"`. **Step 4:** `python -m pytest -q` → PASS. Commit `feat: edit keyboard inputs`.
