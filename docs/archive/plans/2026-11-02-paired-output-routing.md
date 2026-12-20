# Paired MIDI Output Routing Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** MIDI feedback and mirroring for an assigned control go out through the output port paired with the control's input port in **MIDI > Manage MIDI Device Endpoints**, not through the input-only device the scan happened to record.

**Architecture:** *Scan* records the enumerated input-only device (`device_id == "rtmidi:input:<port name>"`, no output). The pairing of that input with an output exists only on a configured device profile (`MidiDeviceInfo` in `MidiService._infos` that has the same `input_id`/`input_name` **and** an `output_name`). A single resolver `MidiService._owning_profile_id(device_id)` maps an input-only device to that profile; inbound matching, device registration, outbound feedback, mirroring and scan results all go through it. Stored assignments are never rewritten, so existing ones work without re-scanning.

**Tech Stack:** Python 3.11+, PySide6, python-rtmidi (faked in `tests/fakes.py`), pytest. Baseline: 133 tests pass on `feature/midi-control-assignment` (8 commits ahead of origin, unpushed).

**Spec:** the user's chat requests: "send output using the mapped MIDI-OUT device, not the mapped input device… for the crescendo Active checkbox 'Arduino-Leonardo-1' is assigned but it only accepts input; its output is 'Arduino-Leonardo-3'", confirmed: the mapping is the device profile in *MIDI > Manage MIDI Device Endpoints* (Input Port + Output Port).

## Global Constraints

- Work on the current branch; TDD; do not push (the user said "Not yet" earlier and has not asked again).
- Never rewrite or migrate stored `MidiControlAssignment.device_ids`; resolution happens at use time.
- A device with its own `output_name` resolves to itself. An input with no claiming profile stays input-only (feedback skipped silently, as today).
- If several profiles claim the same input, pick the first in sorted `device_id` order (deterministic).
- Echo suppression (`_recent_mirrors`) must be keyed by the id of the **registered device that will receive the echo** (`device.device_id`), because echoes arrive on that device's input.
- Never open the same input port twice: an input-only device that has an owning profile must not be registered alongside it.
- Existing channel mappings, profile formats and the 133 passing tests keep working.

## Review Focus

- Echo of a feedback note arriving on the profile's input is dropped (key uses the profile id, not the assignment's input-only id). (Task 2)
- Two profiles claim the same input: deterministic choice, no crash. (Task 1)
- Profile deleted/renamed after the assignment was made: falls back to input-only, silent, no crash. (Task 1)
- Output port of the owning profile is unplugged: silent skip, state still changes. (Task 2)
- "Any connected device" assignments still send nothing and do not register both the input-only device and its profile. (Task 1)

## File Structure

- Modify `organizer/services/midi_service.py` — resolver, registration, inbound match, outbound/mirror target, scan result.
- Modify `tests/test_midi_assignments.py` — new `_paired_setup` helper and tests.
- Modify `README.md`, `CLAUDE.md` — one paragraph each.

---

### Task 1: Resolve an input-only device to its owning profile (registration and inbound)

**Files:**
- Modify: `organizer/services/midi_service.py` (`_assigned_device_ids`, `_emit_assignment_message`, new `_owning_profile_id`)
- Test: `tests/test_midi_assignments.py`

**Interfaces:**
- Produces: `MidiService._owning_profile_id(self, device_id: str) -> str` — returns `device_id` unchanged when its info is unknown or has an `output_name`; otherwise the smallest `device_id` among `_infos` entries other than itself that have an `output_name` and whose `input_id` equals this info's `input_id` (both not None) or whose `input_name` equals this info's `input_name` (both not None); else `device_id`. Reads `_infos` under `self._lock`.
- Changes: `_assigned_device_ids()` maps every `assignment.device_ids` entry through `_owning_profile_id`, and for `device_ids is None` uses `{self._owning_profile_id(i.device_id) for i in infos if i.input_name is not None}`; `_emit_assignment_message` matches `device_id in {self._owning_profile_id(d) for d in assignment.device_ids}`.
- Test helper (add to `tests/test_midi_assignments.py`): `_paired_setup(tmp_path)` — like `_controller_setup(harness=False)` but with FakeRtMidi inputs `["Arduino Leonardo 1", "Other 2", "ORGANizer"]`, outputs `["Arduino Leonardo 3", "Other 2", "ORGANizer"]`; device profile `MidiDeviceInfo("leonardo", "Leonardo", "Arduino Leonardo 1", "Arduino Leonardo 3", 0, 0, input_id="rtmidi:input:Arduino Leonardo 1", output_id="rtmidi:output:Arduino Leonardo 3")` saved via `organ_service.set_device_infos`; constant `IN_ID = "rtmidi:input:Arduino Leonardo 1"`; helper `_out_sent(setup, port_name)` returning the `sent` list of the `FakeMidiOut` whose `opened_port` equals `rtmidi.output_ports.index(port_name)`. The voice is assigned with `device_ids=[IN_ID]` (what Scan stores).

- [ ] **Step 1: Write failing tests:**
  - `test_owning_profile_resolution`: `_owning_profile_id(IN_ID) == "leonardo"`; `_owning_profile_id("leonardo") == "leonardo"`; `_owning_profile_id("rtmidi:input:Other 2") == "rtmidi:input:Other 2"`; unknown id returned unchanged; with a second profile `"aardvark"` claiming the same input → `"aardvark"` (sorted-first).
  - `test_assignment_on_input_port_is_dispatched_via_owning_profile`: fire `[0x91,60,100]` on the input port of Leonardo 1 → `setup.voice.enabled` and `setup.received` has one entry whose device id is `"leonardo"`.
  - `test_input_only_device_and_its_profile_are_not_both_registered`: after `connect()`, `{d.device_id for d in setup.midi.driver.devices}` contains `"leonardo"` and not `IN_ID`; same when the assignment is `device_ids=None`.
  - `test_deleted_profile_falls_back_to_input_only`: remove the profile from `_infos` → `_owning_profile_id(IN_ID) == IN_ID`, `poll_messages()` does not raise.
- [ ] **Step 2:** `timeout 100 python -m pytest tests/test_midi_assignments.py -q -k "owning_profile or via_owning or both_registered or deleted_profile"` → FAIL.
- [ ] **Step 3: Implement** per Interfaces.
- [ ] **Step 4:** `timeout 120 python -m pytest -q` → all pass.
- [ ] **Step 5: Commit** — `git add -A organizer tests && git commit -m "Resolve input-only assignment devices to their owning device profile"`

### Task 2: Send feedback and mirror through the paired output

**Files:**
- Modify: `organizer/services/midi_service.py` (`_output_targets`, `_send_control_note`, `mirror_input_message`, new `_output_device`)
- Test: `tests/test_midi_assignments.py`

**Interfaces:**
- Consumes: `_owning_profile_id` (Task 1), `_paired_setup`, `_out_sent`.
- Produces: `MidiService._output_device(self, device_id: str) -> MidiDevice | None` — the registered device `device_id` if it exists and `output_connected`; else the registered device for `_owning_profile_id(device_id)` if `output_connected`; else None.
- Changes: `_output_targets` returns de-duplicated resolved ids (`_owning_profile_id`) and compares `exclude_device_id` against the resolved id; `_send_control_note` sends through `_output_device(device_id)` and records the echo key with that device's own `device_id`; `mirror_input_message` sends through `_output_device(device_id)` (its existing error messages stay for the no-output case).

- [ ] **Step 1: Write failing tests** (voice assigned `device_ids=[IN_ID]`, `setup.connect()`):
  - `test_feedback_goes_to_paired_output_port`: `sync_control_outputs({cid: False})` then `{cid: True}` → `_out_sent(setup, "Arduino Leonardo 3") == [[0x91,60,127]]`; the `"Other 2"` output has nothing.
  - `test_pulse_goes_to_paired_output_port`: `pulse_control_output(cid)` → On then Off on Leonardo 3.
  - `test_mirror_goes_to_paired_output_port`: fire `[0x91,60,100]` on the Leonardo 1 input → mirrored `[[0x91,60,100]]` on Leonardo 3 (and no error emitted).
  - `test_feedback_echo_on_profile_input_is_dropped`: after a feedback On, feed the same packet back on the Leonardo 1 input → `setup.received == []`, voice unchanged.
  - `test_origin_exclusion_uses_resolved_device`: `sync_control_outputs(..., exclude_device_id="leonardo")` → nothing sent.
  - `test_unpaired_input_feedback_is_silent`: assignment on `"rtmidi:input:Other 2"` with its own profile absent (Other 2 has no paired output profile) → no exception, `error_occurred` not emitted, nothing sent.
  - `test_unplugged_paired_output_is_silent`: remove `"Arduino Leonardo 3"` from `rtmidi.output_ports`, `_rescan()`, change state → no exception, no `error_occurred` from the feedback path.
- [ ] **Step 2:** run them (`-k "paired_output or unpaired_input or origin_exclusion_uses or unplugged_paired or feedback_echo_on_profile"`) → FAIL.
- [ ] **Step 3: Implement** per Interfaces.
- [ ] **Step 4:** `timeout 120 python -m pytest -q` → all pass.
- [ ] **Step 5: Commit** — `git commit -am "Send feedback and mirror through the device profile's paired output"`

### Task 3: Scan records the owning profile; docs

**Files:**
- Modify: `organizer/services/midi_service.py` (control-assignment-scan branch of the job-finished handler near `assignment_scan_result.emit`)
- Modify: `README.md`, `CLAUDE.md`
- Test: `tests/test_midi_assignments.py`

**Interfaces:**
- Consumes: `_owning_profile_id`.
- Changes: the emitted `assignment_scan_result(control_id, info, message)` carries the owning profile's `MidiDeviceInfo` (looked up in `_infos`) when `_owning_profile_id(info.device_id) != info.device_id`; otherwise the original `info`.

- [ ] **Step 1: Write failing test** `test_scan_result_reports_the_owning_profile` (pattern of `test_control_assignment_scan_listens_to_any_input_and_learns_channel_note`, using `_paired_setup`): scan, fire `[0x92,67,110]` on the Leonardo 1 input → emitted `info.device_id == "leonardo"` and `info.name == "Leonardo"`; and `test_scan_of_unpaired_input_reports_input_device` for `"Other 2"` → `info.device_id == "rtmidi:input:Other 2"`.
- [ ] **Step 2:** run → FAIL.
- [ ] **Step 3: Implement** per Interfaces; add a README sentence under *MIDI control assignment* ("Feedback and mirroring use the Output Port paired with the input in Manage MIDI Device Endpoints; an input with no paired profile cannot receive feedback") and one CLAUDE.md line on `_owning_profile_id`.
- [ ] **Step 4:** `timeout 120 python -m pytest -q` → all pass.
- [ ] **Step 5: Commit** — `git commit -am "Report the owning device profile from control assignment scans; document paired output routing"`

---

## Self-review

- **Coverage:** feedback via paired output → Task 2; mirror via paired output → Task 2; existing assignments work without re-scan → resolution at use time (Tasks 1–2); new scans record the profile → Task 3; no double input open → Task 1; silent when unpaired/unplugged → Task 2.
- **Type consistency:** `_owning_profile_id(str) -> str` and `_output_device(str) -> MidiDevice | None` are defined in Tasks 1–2 and used consistently; `_paired_setup`/`_out_sent`/`IN_ID` defined once in Task 1.
- **Proportion:** three small tasks in one file plus tests.
