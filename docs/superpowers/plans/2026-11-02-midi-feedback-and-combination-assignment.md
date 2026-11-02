# MIDI Feedback Output and Assignable Combination Buttons Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** (1) When an assigned control changes in the app, send the matching Note On/Off to the device(s) it is assigned to; (2) make every control in the Combinations panel assignable and operable from MIDI.

**Architecture:** Builds on `docs/superpowers/plans/2026-11-02-midi-control-assignment.md` (already on this branch). Outbound feedback is diff-based: `MidiService.sync_control_outputs(states, exclude_device_id)` compares a fresh `{control_id: bool}` snapshot with its last one and sends one note per changed, assigned control, so every source of change (mouse, combination recall, MIDI) is covered without touching each call site. One-shot Combination buttons get `pulse_control_output` (Note On then Note Off). Combination controls get their own control-ID family handled in `MainWindow` because their logic lives in the UI layer.

**Tech Stack:** Python 3.11+, PySide6, python-rtmidi (faked in `tests/fakes.py`), pytest. Baseline: `python -m pytest -q` = 109 passed, branch `feature/midi-control-assignment`.

**Spec:** the approved description in chat (user requests: "checking the checkbox in the app should emit MIDI OUT to the device"; "all control buttons in the Combinations system should be assignable"; "any connected device → send nothing"; "one-shot button press in app → Note On followed by Note Off").

## Global Constraints

- Work on the current branch `feature/midi-control-assignment`; TDD (failing test first) for every behavior.
- Outbound message: channel/note from the control's `MidiControlAssignment`; on = `[0x90 | (channel-1), note, 127]`, off = `[0x80 | (channel-1), note, 0]`.
- Outbound targets = devices in `assignment.device_ids` that are registered and `output_connected`. `device_ids is None` ("any connected device") sends **nothing**.
- A change that came from device D is not sent to D by the sync (D already receives the existing mirror); other authorized devices still get it.
- Outbound failures are logged, never `error_occurred` (the 30 ms poll would spam the status bar).
- Every outbound message is recorded in `_recent_mirrors` so a looping device's echo is dropped by the existing echo filter.
- Combination one-shot buttons: Note On presses (runs the same method as a mouse click), Note Off and Note On velocity 0 do nothing. Both are still mirrored to the source device. "Set" is a stateful checkbox: Note On = checked, Note Off = unchecked.
- Existing channel mappings, reserved channels 12–15, profile format keys and the duplicate-note rule are unchanged; new assignments live in `state.midi_assignments`.

## Review Focus

- A combination recall flips many voices at once: each assigned voice sends exactly one note, unassigned ones none, nothing repeats on the next poll. (Task 3)
- "Any connected device" assignment: no output at all, even though the control changes. (Task 2)
- Authorized device unplugged / no output endpoint: no exception, no `error_occurred`, state still changes. (Task 2)
- App startup, profile load and adding an assignment do not blast notes for pre-existing state; only later changes send. (Task 2)
- Device echoes the app-originated note back: no state flip, no second send. (Task 3)
- NoteOff / velocity-0 NoteOn on a one-shot Combination button does nothing; Set honors both. (Task 4)

## File Structure

- Modify `organizer/models/organ_objects.py`, `organizer/models/__init__.py` — Combination control IDs.
- Modify `organizer/services/organ_service.py` — `midi_control_ids()` includes Combination IDs; new `midi_control_states()`.
- Modify `organizer/services/midi_service.py` — outbound sync and pulse.
- Modify `organizer/ui/main_window.py` — poll/sync wiring, Combination panel assignment and dispatch.
- Modify `tests/test_midi_assignments.py` (shared helpers `_controller_setup`, `_fire`, `_sent` already there), `tests/test_organ_service.py`; `README.md`, `CLAUDE.md`.

---

### Task 1: Combination control IDs and control-state snapshot

**Files:**
- Modify: `organizer/models/organ_objects.py`, `organizer/models/__init__.py`, `organizer/services/organ_service.py`
- Test: `tests/test_organ_service.py`

**Interfaces:**
- Produces: `combination_controls() -> dict[str, str]` (ordered `{control_id: display name}`, exported from `organizer.models`), and `COMBINATION_SET_CONTROL_ID: str`. IDs are `midi_control_id("combination", *parts)` with parts: `("cancel",)`, `("reset",)`, `("trigger",)`, `("previous",)` (the "-" button), `("next",)` ("+"), `("step", n)` for n in 10, 100, 1000, -10, -100, -1000, `("truncate", d)` for d in 10, 100, 1000, 0 (labels `___0`, `__0x`, `_0xx`, `0xxx`), `("digit", 0..9)`, `("trigger-digit", 0..9)` (labels `T0`..`T9`), and `("set",)`. Display names start with `"Combinations: "`, e.g. `"Combinations: T3"`.
- Produces: `OrganService.midi_control_states() -> dict[str, bool]` — `midi_control_id("voice", id)` → `voice.enabled`; `("coupler", *key)` → `coupler.enabled` (user toggle); `("general", id)` → `id == active_general_id`; `("controller-active", kind, id)` → `controller.active`. Contains no Combination IDs.
- Changes: `OrganService.midi_control_ids()` now also contains every `combination_controls()` key, so assignment, duplicate check and pruning accept them.

- [ ] **Step 1: Write failing tests** in `tests/test_organ_service.py`: `test_combination_controls_are_unique_and_complete` (36 IDs: 5 + 6 steps + 4 truncations + 10 + 10 + Set; assert `len(ids) == 36` and `len(set(ids)) == len(ids)` and that `midi_control_id("combination","digit",3)` and `COMBINATION_SET_CONTROL_ID` are keys); `test_combination_assignment_is_accepted_and_survives_save_prune` (assign `("combination","trigger")` on a fresh service, call `save()`, assignment still present, duplicate channel/note on `("combination","reset")` raises `ValueError`); `test_midi_control_states_reflects_voice_coupler_general_and_controller` (toggle each, assert the dict values and that no key starts with `"combination:"`).
- [ ] **Step 2:** `python -m pytest tests/test_organ_service.py -q -k "combination_controls or combination_assignment or midi_control_states"` → FAIL (names undefined).
- [ ] **Step 3: Implement** the three items in Interfaces.
- [ ] **Step 4:** `python -m pytest -q` → all pass.
- [ ] **Step 5: Commit** — `git add organizer tests && git commit -m "Add Combination control IDs and control-state snapshot"`

### Task 2: Outbound feedback in MidiService

**Files:**
- Modify: `organizer/services/midi_service.py`
- Test: `tests/test_midi_assignments.py`

**Interfaces:**
- Consumes: `OrganService.state.midi_assignments`, `MidiService._devices`, `_recent_mirrors`, `_echo_key`, `_note_enabled` (existing).
- Produces: `MidiService.sync_control_outputs(self, states: dict[str, bool], exclude_device_id: str | None = None) -> None` — first call stores `states` as baseline and sends nothing; later calls send for each control whose value differs from the baseline (and then replace the baseline), only if assigned; `MidiService.pulse_control_output(self, control_id: str, exclude_device_id: str | None = None) -> None` — sends on then off; private `_send_control_note(self, device_id: str, assignment: MidiControlAssignment, enabled: bool) -> bool` records the echo key then `device.send_message`, catches exceptions with `logger.warning`, never emits `error_occurred`.

- [ ] **Step 1: Write failing tests** (use `_controller_setup`, voice assigned `(2, 60, ["controller-a"])`, `setup.connect()`):
  - `test_first_sync_sets_baseline_without_sending`: `sync_control_outputs({cid: False})` → `_sent(setup,"a") == []`.
  - `test_state_change_is_sent_to_authorized_device_only`: baseline False, then `{cid: True}` → a gets `[[0x91,60,127]]`, b and c nothing; then `{cid: False}` → `[0x81,60,0]` appended; repeating the same dict sends nothing.
  - `test_any_device_assignment_sends_nothing`: assignment `(2,60,None)`; change → all `_sent` empty.
  - `test_origin_device_is_excluded_but_other_authorized_devices_get_it`: `["controller-a","controller-b"]`, `exclude_device_id="controller-a"` → only b sent.
  - `test_unassigned_control_change_sends_nothing`.
  - `test_missing_output_is_silent`: `with_output=False`, collect `error_occurred`; change → no exception, errors empty.
  - `test_pulse_sends_note_on_then_note_off`: `pulse_control_output(cid)` → a `[[0x91,60,127],[0x81,60,0]]`.
  - `test_outbound_note_echoed_back_is_dropped`: after a sync that sent On, feed the sent packet back with `_fire` → `setup.received == []`.
- [ ] **Step 2:** `python -m pytest tests/test_midi_assignments.py -q -k "sync or pulse or outbound or origin_device or any_device_assignment"` → FAIL.
- [ ] **Step 3: Implement** per Interfaces; resolve targets with `[d for d in assignment.device_ids if d != exclude_device_id]` filtered by registered device and `output_connected`. Add `self._control_baseline: dict[str, bool] | None = None` in `__init__`.
- [ ] **Step 4:** `python -m pytest -q` → pass.
- [ ] **Step 5: Commit** — `git commit -am "Send assigned control state changes to authorized devices"`

### Task 3: Wire outbound sync into MainWindow

**Files:**
- Modify: `organizer/ui/main_window.py` (`__init__` timer connection, `_assignment_message_received`)
- Test: `tests/test_midi_assignments.py`

**Interfaces:**
- Consumes: `OrganService.midi_control_states()`, `MidiService.sync_control_outputs`.
- Produces: `MainWindow._control_states() -> dict[str, bool]` (organ states plus `{COMBINATION_SET_CONTROL_ID: self._combination_set_mode}`); `MainWindow._sync_control_outputs(exclude_device_id: str | None = None) -> None`; `MainWindow._poll_midi() -> None` = `midi_service.poll_messages()` then `_sync_control_outputs()`, now the 30 ms timer's slot. `_assignment_message_received` calls `_sync_control_outputs(exclude_device_id=device_id)` after applying state and before mirroring.

- [ ] **Step 1: Write failing tests** with a real `MainWindow` (pattern from `test_midi_updates_checkbox_while_tab_is_hidden`: `harness=False`, `setup.midi.start = lambda: None`, `window._message_timer.stop()`, call `window._poll_midi()` directly):
  - `test_ticking_voice_checkbox_sends_note_on_to_assigned_device`: baseline via one `_poll_midi()`; click `window._voice_toggles[voice_id][0]`; `_poll_midi()` → a `[[0x91,60,127]]`; click again → appended `[0x81,60,0]`.
  - `test_combination_recall_sends_one_note_per_assigned_voice`: three voices, two assigned to a, one not; save a combination with all on; reset; `_poll_midi()` (baseline/offs), `window._trigger_combination(n)`; `_poll_midi()` twice → exactly two On notes on a, no repeats.
  - `test_device_originated_change_is_not_sent_twice_to_origin`: fire `[0x91,60,100]` from a, `_poll_midi()` → `_sent(a)` is only the mirror `[[0x91,60,100]]`.
  - `test_startup_does_not_send_existing_state`: voice enabled before the window is built; first `_poll_midi()` → nothing sent.
- [ ] **Step 2:** run them → FAIL (`_poll_midi` missing).
- [ ] **Step 3: Implement** per Interfaces.
- [ ] **Step 4:** `python -m pytest -q` → pass.
- [ ] **Step 5: Commit** — `git commit -am "Send app-originated control changes to controller devices"`

### Task 4: Assignable Combination buttons

**Files:**
- Modify: `organizer/ui/main_window.py` (`_render_combination_controls`, `_assignment_message_received`)
- Test: `tests/test_midi_assignments.py`

**Interfaces:**
- Consumes: `combination_controls()`, `COMBINATION_SET_CONTROL_ID` (Task 1); `_make_midi_assignable(widget, control_id, name)`; `MidiService.pulse_control_output` (Task 2).
- Produces: `MainWindow._combination_actions: dict[str, Callable[[], None]]` filled during `_render_combination_controls` for every one-shot ID; `MainWindow._press_combination_control(control_id: str) -> None` (mouse path: run the action then `midi_service.pulse_control_output(control_id)`); `MainWindow._apply_combination_control(control_id: str, enabled: bool) -> bool` (device path: Set → `combination_set_checkbox.setChecked(enabled)`; one-shot → run the action only when `enabled`; returns True when a Combination control matched). In `_assignment_message_received`, IDs for which `_apply_combination_control` returns True are handled there (counted as `handled`), the rest go to `OrganService.set_midi_control_state`; after a one-shot press the handler calls `pulse_control_output(control_id, exclude_device_id=device_id)`.
- Every button/checkbox in the panel (Cancel, Reset, Trigger, −, +, six steps, four truncations, 0–9, T0–T9, Set) is passed through `_make_midi_assignable` with its display name from `combination_controls()`; button click handlers call `_press_combination_control`.

- [ ] **Step 1: Write failing tests** (real `MainWindow`, same setup as Task 3):
  - `test_every_combination_control_is_assignable_from_the_panel`: for each `(cid, name)` in `combination_controls()`, the widget registered for it has `contextMenuPolicy() == CustomContextMenu` (look widgets up via a `window._combination_widgets: dict[str, QWidget]` filled in render) — 36 entries.
  - `test_note_on_presses_trigger_digit_and_note_off_does_nothing`: assign `("combination","trigger-digit",3)` to `(2,63,["controller-a"])`; `_fire` `[0x91,63,100]` → `state.selected_combination % 10 == 3` and `window._active_combination == selected`; reset those, `_fire` `[0x81,63,0]` and `[0x91,63,0]` → unchanged. Both packets mirrored to a.
  - `test_note_on_digit_selects_and_set_mode_saves_slot`: Set assigned `(2,70,..)`, digit 5 `(2,71,..)`; Note On set → `combination_set_checkbox.isChecked()`; Note On digit 5 → slot 5 saved and set unchecked; Note Off on Set unchecks it.
  - `test_mouse_click_on_combination_button_pulses_the_device`: baseline, click the Trigger button → a receives `[0x91,note,127],[0x81,note,0]`; "any device" assignment → nothing.
  - `test_set_checkbox_change_is_sent_to_device`: tick Set in the app, `_poll_midi()` → On sent; untick → Off.
  - `test_combination_control_works_while_other_tab_visible`: select Console tab, device Note On on Reset → all voices off.
- [ ] **Step 2:** run → FAIL.
- [ ] **Step 3: Implement** per Interfaces; reuse the existing methods (`_cancel_combinations`, `_reset_combinations`, `_trigger_selected_combination`, `_adjust_combination`, `_truncate_combination`, `_select_combination_digit`, `_select_and_trigger_combination_digit`) as the action targets with the same arguments the current lambdas pass.
- [ ] **Step 4:** `python -m pytest -q` → pass.
- [ ] **Step 5: Commit** — `git commit -am "Make Combination panel controls assignable and MIDI-operable"`

### Task 5: Docs and verification

**Files:** `README.md` (MIDI control assignment section: app→device feedback rules, "any device sends nothing", Combination controls, one-shot semantics), `CLAUDE.md` (one line on `sync_control_outputs`).

- [ ] **Step 1:** Update docs.
- [ ] **Step 2:** `python -m pytest -q` → all pass.
- [ ] **Step 3: Commit** — `git commit -am "Document MIDI feedback output and Combination assignments"`. Do not push until the user confirms.

---

## Self-review

- **Coverage:** feedback for mouse ticks, recall and Set → Tasks 2–4; "any device sends nothing" → Task 2; one-shot Note On/Off → Tasks 2 and 4; every Combination control assignable (36 IDs) → Tasks 1 and 4; persistence/dup/prune → Task 1; echo safety → Tasks 2–3; device-press mirroring unchanged and extended to buttons → Task 4.
- **Type consistency:** `sync_control_outputs`/`pulse_control_output` names and signatures match across Tasks 2–4; `_control_states` includes Set only at the UI layer; `combination_controls()` is the single source for IDs, names and widget registration.
- **Proportion:** code-light; bodies left to the implementer.
