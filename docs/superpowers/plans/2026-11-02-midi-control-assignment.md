# MIDI Control Assignment Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Finish the unfinished MIDI control assignment feature so every on/off instrument control can be bound to a MIDI channel/note, learned via "Scan", persisted in the instrument profile, mirrored to the originating device, and loop-safe.

**Architecture:** Commit `66635e3` already added the shared mechanism: `MidiControlAssignment` and `midi_control_id()` (`organizer/models/organ_objects.py`), `OrganState.midi_assignments` (serialized in the profile `state`), `OrganService.set_midi_assignment / set_midi_control_state / has_midi_control`, `MidiService.scan_for_control_assignment / assignment_message_received / mirror_input_message`, `MidiAssignmentDialog`, and right-click wiring for voices, couplers, generals and controller "Active" checkboxes. This plan closes the gaps between that code and the spec; it does not rebuild it.

**Tech Stack:** Python 3.11+, PySide6, python-rtmidi (faked in `tests/fakes.py`), pytest. Baseline: `python -m pytest` = 92 passed.

**Spec:** `docs/midi-ui-assignment.md`

## Global Constraints

- Control IDs stay `midi_control_id(kind, *parts)`; never widget references or display names.
- NoteOn velocity 0 is NoteOff; only NoteOn/NoteOff (0x90/0x80) are control events.
- Assignment channel is 1–16, note 0–127; reserved logical channels 12–15 and existing channel mappings are not changed.
- One physical MIDI input connection per device; no per-control connections (reuse `scan_for_control_assignment`'s job mechanism).
- Assignments live only in the main profile `state["midi_assignments"]`, never in crescendo/combination files; old profiles without the key must still load.
- Mirror goes only to the originating device, via its existing output endpoint.
- Tests use `tests/fakes.py`; no hardware. Run with `python -m pytest`.

## Review Focus

- NoteOn velocity 0 arriving as a repeat on an already-off control: no state change, no error. (Task 3)
- CC / program change / pitch bend / short or malformed packets on an assigned channel: ignored, no mirror. (Task 3)
- Output of the originating device wired back to its own input (loop cable, loopMIDI): one state change, one mirror, no storm. (Task 3)
- Control deleted (voice, general, controller, keyboard) while assigned: assignment removed, no stale IDs saved. (Task 1)
- Two controls given the same channel/note on overlapping devices: rejected with a clear message rather than both firing. (Task 1)
- Dialog closed/cancelled/Esc during Scan: learning stops and normal control dispatch resumes. (Task 2)

## Decisions made in this plan (my calls — please check)

1. **Duplicate channel+note on overlapping device scope is rejected** (Task 1). Overlap = either side `device_ids is None` or the lists intersect.
2. **Every recognized control message is mirrored** to its originating device, even if it did not change state (spec §5), but only when at least one matching control was handled without error. State changes still happen only on actual change (spec §4).
3. **Echo suppression** by remembering mirrored raw messages per device for 0.5 s and dropping an identical inbound packet once.
4. **Learning mode suspends control dispatch** so the Scan press never toggles anything.
5. **UI-originated changes (mouse) are not echoed back to controller devices** — out of scope; spec §5 only covers messages received from a device.
6. **Per-stage Crescendo controls are not given assignments.** Stage matrix cells are configuration (stage × voice/coupler), not live on/off controls; Crescendo activation already has one (`controller-active`). *This is the one item that needs your confirmation* — see handoff.

## File Structure

- Modify `organizer/services/organ_service.py` — conflict check, pruning, public `midi_control_ids()`.
- Modify `organizer/services/midi_service.py` — learning-mode suppression, echo suppression, single ID lookup per message.
- Modify `organizer/ui/main_window.py` — mirror policy in `_assignment_message_received`.
- Modify `organizer/ui/dialogs/midi_assignment_dialog.py` — scan lifecycle, signal disconnect.
- Modify `tests/test_midi_assignments.py` (+ `tests/test_organ_service.py` for Task 1) — scenarios 1–10.
- Modify `README.md` — user-facing section.

---

### Task 1: Assignment integrity in OrganService

**Files:**
- Modify: `organizer/services/organ_service.py` (`set_midi_assignment`, `_midi_control_ids`, `delete_general`, `remove_keyboard`, `remove_controller`, `remove_voice`, `remove_voices`)
- Test: `tests/test_organ_service.py`

**Interfaces:**
- Produces: `OrganService.midi_control_ids() -> set[str]` (public rename of `_midi_control_ids`; keep `has_midi_control`); `set_midi_assignment` raises `ValueError("MIDI note is already assigned to another control")` on overlap; private `_prune_midi_assignments() -> None` called after every structural removal, before `save()`.

- [ ] **Step 1: Write failing tests** in `tests/test_organ_service.py`:
  - `test_duplicate_note_on_overlapping_devices_is_rejected`: assign voice A `(1, 60, None)`; assigning voice B `(1, 60, ["x"])` raises `ValueError`; `(1, 60, ["x"])` then `(1, 60, ["y"])` on two voices succeeds; reassigning the same control to its own channel/note succeeds.
  - `test_removing_controls_prunes_their_assignments`: assign a voice, general, coupler-bearing keyboard, and a Swell `controller-active`; after `remove_voice`, `delete_general`, `remove_keyboard`, `remove_controller("Swell", id)` assert `state.midi_assignments` has none of the removed IDs and still has unrelated ones.
- [ ] **Step 2:** Run `python -m pytest tests/test_organ_service.py -k "midi or prunes or duplicate_note" -v` → FAIL.
- [ ] **Step 3: Implement** the overlap check in `set_midi_assignment` (compare against every *other* control's assignment) and `_prune_midi_assignments()` (drop IDs not in `midi_control_ids()`), called in each removal method before its `save()`. Rename `_midi_control_ids` → `midi_control_ids` and update callers.
- [ ] **Step 4:** Run `python -m pytest -q` → all pass.
- [ ] **Step 5: Commit** — `git add organizer/services/organ_service.py tests/test_organ_service.py && git commit -m "Reject duplicate MIDI assignments and prune assignments of removed controls"`

### Task 2: Learning-mode suppression and dialog lifecycle

**Files:**
- Modify: `organizer/services/midi_service.py` (`_emit_assignment_message`, `scan_for_control_assignment`, `cancel_automatic_scan`)
- Modify: `organizer/ui/dialogs/midi_assignment_dialog.py`
- Test: `tests/test_midi_assignments.py`

**Interfaces:**
- Consumes: `MidiService._assignment_scan_control_id` (set while a control scan runs).
- Produces: `_emit_assignment_message` returns without emitting while `_assignment_scan_control_id is not None`; `MidiService.cancel_automatic_scan()` also clears `_assignment_scan_control_id`; `MidiAssignmentDialog.done(result)` override cancels an active scan and disconnects its two `midi_service` signal connections.

- [ ] **Step 1: Write failing tests:**
  - `test_controls_do_not_fire_while_learning`: assigned voice `(1, 60)`; start `scan_for_control_assignment`; fire `[0x91, 60, 100]` on the registered device, `poll_messages()`; assert `assignment_message_received` not emitted and `voice.enabled` is False.
  - `test_dialog_close_cancels_scan_and_disconnects`: build `MidiAssignmentDialog` with a real `MidiService`, click `scan_button`, call `dialog.reject()`; assert the service reports no active scan job and a later `assignment_scan_result.emit(...)` does not change `dialog.detected_label` text.
- [ ] **Step 2:** Run both → FAIL.
- [ ] **Step 3: Implement** as in Interfaces. Replace `_cancel`'s direct cancel with the `done()` override so Esc and window-close behave identically.
- [ ] **Step 4:** Run `python -m pytest tests/test_midi_assignments.py -v` → PASS.
- [ ] **Step 5: Commit** — `git commit -am "Suspend control dispatch while learning; cancel scan when assignment dialog closes"`

### Task 3: Mirror policy and feedback-loop protection

**Files:**
- Modify: `organizer/services/midi_service.py` (`mirror_input_message`, `_emit_assignment_message`)
- Modify: `organizer/ui/main_window.py` (`_assignment_message_received`)
- Test: `tests/test_midi_assignments.py`

**Interfaces:**
- Consumes: `OrganService.midi_control_ids()` (Task 1) — call once per incoming message instead of `has_midi_control` per assignment.
- Produces: module constant `MIRROR_ECHO_WINDOW_SECONDS = 0.5`; `MidiService._recent_mirrors: dict[tuple[str, tuple[int, ...]], float]` (monotonic expiry); `_emit_assignment_message` drops a packet whose `(device_id, tuple(message))` key is present and unexpired (and removes the key); `mirror_input_message` records the key before sending. `_assignment_message_received` mirrors whenever a matching control handled the message without error, not only when state changed.

- [ ] **Step 1: Write failing tests** (existing harness style, devices with output endpoints):
  - `test_repeated_note_on_mirrors_but_changes_state_once`: fire `[0x91,60,100]` twice (after clearing echo window by advancing a patched clock or using different velocity `[0x91,60,101]`); assert voice enabled, two mirrors sent, a counter on `organ_service.set_voice_enabled` returning True exactly once.
  - `test_note_on_velocity_zero_is_note_off`: enable voice, fire `[0x91,60,0]` → disabled, mirrored `[0x91,60,0]`.
  - `test_non_note_messages_are_ignored`: fire `[0xB1,60,127]`, `[0xC1,5]`, `[0xE1,0,64]`, `[0x91,60]` → no state change, `output_endpoint._port.sent == []`.
  - `test_mirrored_message_looped_back_is_not_reprocessed`: after the first fire, feed `output_endpoint._port.sent[-1]` back through `input_endpoint._port.fire`; assert state unchanged, still exactly one message sent, and no second `assignment_message_received`.
  - `test_unconnected_output_still_applies_state`: device with no output endpoint: voice toggles, `error_occurred` emitted once, no exception.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3: Implement** per Interfaces; prune expired `_recent_mirrors` entries on each insert. Keep `mirror_input_message`'s existing error behavior.
- [ ] **Step 4:** Run `python -m pytest -q` → all pass.
- [ ] **Step 5: Commit** — `git commit -am "Mirror assigned MIDI messages to the source device with echo suppression"`

### Task 4: Spec scenario coverage (tests only, fix whatever they expose)

**Files:**
- Test: `tests/test_midi_assignments.py`

**Interfaces:** Consumes everything above; real `MainWindow(organ_service, midi_service)` offscreen where noted (it starts its own 30 ms poll timer; call `midi_service.poll_messages()` directly and `app.processEvents()`).

- [ ] **Step 1: Write tests** (scenario numbers from the spec §8):
  - #2 `test_coupler_assigned_for_any_device_is_controlled_by_a_third_device`: assignment `device_ids=None` learned from device A (via `assignment_scan_result`), fired from device C → coupler enabled, mirror goes to C only.
  - #3 `test_two_devices_control_different_components_independently`: A→voice, B→general, C→coupler in one session; each only moves its own control; A sending B's note does nothing (device not authorized).
  - #4 `test_general_checkbox_follows_active_state_from_any_source`: `GeneralsMatrix.render(...)` with the general active → its `QCheckBox` is checked; `organ_service.set_general_active` via MIDI then `_render_all` → checked; deactivation via NoteOff → unchecked.
  - #5 `test_midi_updates_checkbox_while_tab_hidden`: real `MainWindow`; `tab_widget.setCurrentWidget(window.console_page)`; fire assigned voice NoteOn; locate the voice `QCheckBox` via `window._voice_toggles[voice.voice_id][0]` (adjust to the actual container) → `isChecked()` True.
  - #10 `test_assignment_survives_device_disconnect_and_reconnect`: assign to `controller-a`, remove its port from `FakeRtMidi`, `_rescan()`; `state.midi_assignments` unchanged and saved profile still contains it; restore port, rescan, fire → works.
- [ ] **Step 2:** Run `python -m pytest tests/test_midi_assignments.py -v`. Any failure is a real defect: fix in the owning module with the smallest change and re-run.
- [ ] **Step 3:** Run `python -m pytest -q` → all pass.
- [ ] **Step 4: Commit** — `git commit -am "Cover MIDI assignment scenarios across devices, tabs and disconnects"`

### Task 5: Documentation, verification, push

**Files:**
- Modify: `README.md` (new "MIDI control assignment" section: right-click → Scan → Save, authorized devices, NoteOn/NoteOff semantics, mirroring, echo suppression, profile storage, duplicate-note rejection); `CLAUDE.md` Architecture bullet for `midi_assignments`.

- [ ] **Step 1:** Edit the docs.
- [ ] **Step 2:** Run `python -m pytest -q` → all pass; launch `python -m organizer.main` offscreen-safe smoke is optional (no loopMIDI needed).
- [ ] **Step 3: Commit** — `git commit -am "Document MIDI control assignment"`
- [ ] **Step 4:** `git push -u origin feature/midi-control-assignment` (spec §9 requires the push; do it only after Step 2 passes).

---

## Self-review

- **Spec coverage:** §1 scope (voices, couplers, generals, controller Active for swell/general swell/crescendo) already wired; stage-level crescendo = decision 6. §2 checkbox/shared state: generals converted in `66635e3`, verified Task 4 #4. §3 dialog/scan: exists; lifecycle fixed Task 2. §4 NoteOn/Off: Task 3. §5 mirror + loops: Task 3. §6 persistence + legacy load: exists and tested; pruning Task 1, disconnect Task 4. §7 tab independence: Task 4 #5. §8 scenarios 1, 6, 8, 9 already in file; 2, 3, 4, 5, 7, 10 added in Tasks 3–4. §9 summary/branch/push: Task 5 and final report.
- **Type consistency:** `midi_control_ids()` introduced in Task 1, consumed in Task 3; `_assignment_scan_control_id` is the existing attribute.
- **Proportion:** plan is code-light; bodies are left to the implementer.
