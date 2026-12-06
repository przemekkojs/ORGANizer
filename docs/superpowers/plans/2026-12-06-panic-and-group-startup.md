# Panic Buttons and Fonds/Anches Startup State Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add two always-visible Panic buttons (registers, keyboards) that silence everything immediately without any confirmation, and send Fonds/Anches switch state to assigned controllers at startup.

**Architecture:** A new `MidiCommunicationDriver.panic(...)` flushes the output queue, drops pending confirmations and sends a blind burst of Note Off / CC 123 / CC 120. `MidiService` builds the message lists and orchestrates (wire first, then silent model reset, then device feedback). Buttons live in the `WindowChrome` corner container next to the window buttons, so the existing meter placement shrinks around them automatically. Startup group state extends `MidiService._send_startup_couplers`.

**Tech Stack:** Python 3.11+, PySide6, python-rtmidi (faked in tests), pytest.

**Spec:** `docs/superpowers/specs/2026-12-06-panic-and-group-startup-design.md`

## Global Constraints

- Panic must NOT use `request_change` / `ChangeRequestManager.request` (no confirmation, no timeout, no rollback).
- Panic Registers: all voices, couplers (including default-ON same-keyboard unisons: **all OFF**) and tremolos go OFF in the model; the active General and Crescendo are deactivated. Fonds/Anches and Reed/Mixture switch states are NOT changed.
- Panic Keyboards: Note Off for notes 0-127 on logical channels 1-11 and 16, plus CC 123 (All Notes Off) and CC 120 (All Sound Off) on each of those channels; `SoundService.release_all()`; held-note re-targets cleared. Registers panic sends CC 123/120 on channels 12, 14, 15 as well.
- Targets: the host (virtual Output port) and every device with a connected MIDI OUT. Devices without an OUT are never sent to.
- One click, no confirmation dialog. No new persistence. `midi/` and `sound/` stay Qt-free; follow the facade + component pattern (`MidiService`/`OrganService` stay thin).
- The working tree has uncommitted user work in `engine_adapter.py`, `cancelers.py`, `combinations.py`, `midi_assignments.py`, `requests.py`, `organ_service.py`, `main_window.py`, `voices_panel.py`, `tests/test_combinations.py`, `tests/test_organ_service.py`. Put new tests in the NEW file `tests/test_panic.py` (and `tests/test_group_startup.py`). Do not commit; the final task asks the user how to commit.

## Review Focus

- Output port down / no engine / no active profile: Panic must not raise; the model still resets (Registers) and the sound engine is still released (Keyboards). Test: `test_panic_without_virtual_port_does_not_raise`.
- A host or device that never answers while a change is pending: after Panic no timeout rollback may re-send On. Test: `test_panic_drops_pending_requests_so_no_rollback`.
- A confirming device that mirrors the Off burst must not turn the echoes into `External` change requests. Test: `test_panic_echoes_are_absorbed`.
- Panic while a General and Crescendo are active: nothing may switch a register back on afterwards. Test: `test_panic_registers_deactivates_general_and_crescendo`.
- Double press / Panic before the first scan is idempotent. Test: `test_panic_twice_is_idempotent`.
- A group assignment on a device without OUT or an unassigned group at startup sends nothing and does not error. Test: `test_startup_group_state_skips_unassigned`.

---

### Task 1: Driver-level panic

**Files:**
- Modify: `midi/confirmation.py` (add `ConfirmationTracker.clear`)
- Modify: `midi/communication_driver.py` (add `panic`)
- Test: `tests/test_panic.py` (new). Follow the fake-rtmidi pattern of the existing communication-driver tests (find with `grep -l MidiCommunicationDriver tests`).

**Interfaces:**
- Produces: `ConfirmationTracker.clear() -> None` (drops all pending requests and echo expectations).
- Produces: `MidiCommunicationDriver.panic(self, controls: Iterable[tuple[ControlKey, int]] = (), raw: Iterable[list[int]] = (), *, release_holds: bool = False) -> None`. Thread-safe, callable from the UI thread, never raises for an unavailable port or device.

- [ ] **Step 1: Write failing tests** in `tests/test_panic.py`:
  - `test_panic_sends_raw_messages_to_host_and_output_devices`: driver with a fake virtual output and one device with OUT and one without; `panic(raw=[[0x90, 60, 0]])`; assert the virtual output and the OUT device received `[0x90,60,0]`, the no-OUT device nothing.
  - `test_panic_flushes_queued_output_first`: put 5 stale messages in the output queue (output thread not consuming), call `panic(raw=[msg])`; assert the stale messages are never sent and `msg` is.
  - `test_panic_drops_pending_requests_so_no_rollback`: `request_change(key, 1, 0)` with an unresponsive host, then `panic()`, advance the clock past 1 s; assert no `on_timeout` callback and no rollback message.
  - `test_panic_echoes_are_absorbed`: `panic(controls=[(key, 0)])` with a confirming device that mirrors it; assert no `on_external` callback.
  - `test_panic_without_virtual_port_does_not_raise`.
  - `test_panic_release_holds_clears_note_holds`: assert `_note_holds` is empty only when `release_holds=True`.
- [ ] **Step 2: Run** `python -m pytest tests/test_panic.py -q`. Expected: FAIL (`AttributeError: panic`).
- [ ] **Step 3: Implement** `ConfirmationTracker.clear` (reset pending queues, tombstones and `_echo_deadlines`) and `MidiCommunicationDriver.panic`: (1) `_drain(self._output_queue)`; (2) under `self._confirm_lock`: `self._tracker.clear()` and `self._origin_replies.clear()`; (3) for each `(key, value)` in `controls`, `_send_unconfirmed(key, value, set(self._confirmer_resolver(key)), "panic")` so echoes are registered; (4) for each `raw` message, `_send_virtual_message` (if the port is available) and `_send_device_message` to every device with `output_connected`, using a no-op failure callback; (5) if `release_holds`, clear `self._note_holds` under `self._lock`.
- [ ] **Step 4: Run** `python -m pytest tests/test_panic.py tests/ -q -k "panic or confirmation or communication"`. Expected: PASS.

### Task 2: Silent register reset in the model

**Files:**
- Modify: `organizer/services/organ_components/requests.py` (add `ChangeRequestManager.clear_pending`)
- Modify: `organizer/services/organ_service.py` (add `panic_reset_registers`; delegate to a new method in a component, e.g. `organ_components/voices.py` or a small new `organ_components/panic.py`, keeping the facade thin)
- Test: `tests/test_panic.py`

**Interfaces:**
- Produces: `ChangeRequestManager.clear_pending() -> None` (clears `_pending`, `_suppressed`, `_suppressed_groups`).
- Produces: `OrganService.panic_reset_registers() -> None`: sets every `Voice`/`Coupler`/`Tremolo` to `enabled=False, crescendo_enabled=False, general_enabled=None` (`Tremolo.announced = False`), `active_general_id = None`, deactivates the Crescendo controller (`state.crescendo.active = False`, then `_apply_current_crescendo_value()`), calls `state.refresh_cancellations()`, and calls `clear_pending()`. Sends nothing through the requester. Uses `host._general_switched_off(previous_general_id)` so the General's devices get Off (unconfirmed).

- [ ] **Step 1: Write failing tests** (use the service fixture style of `tests/test_organ_service.py`, a recording fake requester):
  - `test_panic_registers_turns_everything_off`: voices, a default-ON unison coupler, a tremolo on; after reset every `is_enabled` is False.
  - `test_panic_registers_deactivates_general_and_crescendo`: with an active General and an active Crescendo controller, after reset `active_general_id is None`, no voice has `crescendo_enabled`, and moving the Crescendo controller value afterwards enables nothing.
  - `test_panic_registers_keeps_group_switches`: `general_fonds_on`/`general_anches_on`, keyboard `fonds_on`/`anches_on` and R/M cancelers unchanged.
  - `test_panic_registers_sends_no_requests`: the fake requester records no `request`/`flush` calls.
  - `test_panic_twice_is_idempotent`.
- [ ] **Step 2: Run** `python -m pytest tests/test_panic.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** as specified in Interfaces.
- [ ] **Step 4: Run** `python -m pytest tests/test_panic.py tests/test_organ_service.py tests/test_combinations.py -q`. Expected: PASS.

### Task 3: MidiService panic orchestration

**Files:**
- Modify: `organizer/services/midi_components/engine_adapter.py` (add `panic_registers_off`)
- Modify: `organizer/services/midi_service.py` (add `panic_registers`, `panic_keyboards`; wire `sound_service` release through a signal)
- Test: `tests/test_panic.py`

**Interfaces:**
- Consumes: `MidiCommunicationDriver.panic` (Task 1), `OrganService.panic_reset_registers` (Task 2), `voice_key(voice_id)` and `coupler_key(midi_note)` from `engine_adapter.py`, `AssignmentFeedback.send_state_feedback(control_id)`.
- Produces: `EngineAdapter.panic_registers_off() -> None`: one `engine.panic(controls=[(voice_key(i), 0) for i in range(256)] + [(coupler key of each state coupler, 0)], raw=[CC 123 and CC 120 on channels 12, 14, 15])`.
- Produces: `MidiService.panic_registers() -> None`: (1) adapter wire burst (no-op without an engine, never raises), (2) `organ_service.panic_reset_registers()`, (3) `_feedback.send_state_feedback` for every voice, coupler and tremolo control id that has an assignment (device LEDs, tremolo notes), (4) emit `control_state_changed`-style refresh not needed: the UI refreshes in Task 5.
- Produces: `MidiService.panic_keyboards() -> None`: `engine.panic(raw=<128 Note Off + CC 123 + CC 120 on channels 1-11 and 16>, release_holds=True)`; then emit the existing `note_inputs_reset` signal (it already makes `SoundService.release_all()` run).

- [ ] **Step 1: Write failing tests**: `test_panic_registers_burst_covers_all_voice_and_coupler_keys` (fake driver records `panic` args: 256 voice keys with value 0, every coupler key, CC 123/120 on 12/14/15); `test_panic_keyboards_covers_channels_and_notes` (exactly channels 1-11 and 16, 128 Note Offs + 2 CCs each, `release_holds=True`); `test_panic_keyboards_emits_note_inputs_reset`; `test_panic_registers_sends_feedback_for_assigned_voice`; `test_panic_without_engine_does_not_raise`.
- [ ] **Step 2: Run** `python -m pytest tests/test_panic.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** as specified; extend `tests/fakes.py` only if the fake driver needs a recording `panic` method (add it there, additive).
- [ ] **Step 4: Run** `python -m pytest tests/test_panic.py tests/test_midi_assignments.py -q`. Expected: PASS.

### Task 4: Fonds/Anches state at startup

**Files:**
- Modify: `organizer/services/midi_service.py` (`_send_startup_couplers`, ~line 482)
- Test: `tests/test_group_startup.py` (new; model on the `_send_startup_couplers` test near `tests/test_midi_assignments.py:1896`)

**Interfaces:**
- Consumes: `EngineAdapter.send_state(control_id, value) -> bool`, `OrganService.group_state(kind, scope) -> bool`, `midi_control_id("canceler", kind, scope)`, `GENERAL_SCOPE` (from `organ_components/cancelers.py`).
- Produces: after the first completed rescan, for `kind in ("anches", "fonds")` and for every keyboard id plus `GENERAL_SCOPE`, `send_state(midi_control_id("canceler", kind, scope), int(group_state(kind, scope)))`. Controls without a route (no assignment) return False and are skipped silently. Still once per run.

- [ ] **Step 1: Write failing tests**: `test_startup_sends_group_state_to_assigned_device` (device with OUT assigned to `canceler:anches:<kb>`; after the first rescan it receives Note On for that assignment; with `anches_on=False` it receives Note Off); `test_startup_group_state_covers_general_scope`; `test_startup_group_state_skips_unassigned` (no messages, no error); `test_startup_group_state_sent_once`.
- [ ] **Step 2: Run** `python -m pytest tests/test_group_startup.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** the loop inside `_send_startup_couplers`, after the couplers. Check in a test that the route for a group assignment really has the assigned device as confirmer (the canceler routing in `engine_adapter.build_routes` ~lines 186-204); if the host is excluded for canceler routes, that is expected (the host does not know the switches).
- [ ] **Step 4: Run** `python -m pytest tests/test_group_startup.py tests/test_midi_assignments.py -q`. Expected: PASS.

### Task 5: Panic buttons in the window chrome

**Files:**
- Modify: `organizer/ui/window_chrome.py` (`WindowChrome.__init__`, buttons before the window buttons in `self.container`)
- Modify: `organizer/ui/main_window.py` (pass handlers at ~line 305; add `_panic_registers`, `_panic_keyboards`)
- Modify: one file in `organizer/styles/` (QSS for the buttons; use an existing theme role such as `error`, never hardcoded colours)
- Test: `tests/test_panic.py` (Qt offscreen, same fixtures as `tests/test_window_chrome*.py` / meters tests)

**Interfaces:**
- Consumes: `MidiService.panic_registers()`, `MidiService.panic_keyboards()` (Task 3).
- Produces: `WindowChrome(window, sound_service=None, on_panic_registers=None, on_panic_keyboards=None)`; buttons `QToolButton#panic-registers` ("Panic R", tooltip "Panic Registers: all registers off") and `QToolButton#panic-keyboards` ("Panic K", tooltip "Panic Keyboards: release all notes"), always visible.
- `MainWindow._panic_registers()` calls `midi_service.panic_registers()` then `self._refresh(Panel.VOICES, Panel.KEYBOARDS, Panel.GENERALS, Panel.CRESCENDO, Panel.CONTROLLERS)` (the Console and Registers update through the normal `_refresh`; `_refresh_non_ui` makes `SoundService.sync()` see the new drawn state). `MainWindow._panic_keyboards()` calls `midi_service.panic_keyboards()` only.

- [ ] **Step 1: Write failing tests**: `test_panic_buttons_exist_and_call_handlers` (click each, handler called once); `test_panic_registers_refreshes_panels` (after click `render_stats` shows the VOICES, GENERALS, CRESCENDO panels rendered or marked dirty); `test_meters_still_fit_next_to_panic_buttons` (`WindowChrome._place_meters` right limit equals the container's left, so meters hide rather than overlap when narrow).
- [ ] **Step 2: Run** `python -m pytest tests/test_panic.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** the buttons and wiring as specified.
- [ ] **Step 4: Run** `python -m pytest -q`. Expected: PASS (full suite; `tests/test_dialogs.py` still passes, no message boxes).

### Task 6: Docs and handover

**Files:**
- Modify: `README.md` (user-facing: Panic buttons, Fonds/Anches startup), `CLAUDE.md` (one bullet each under `midi/`, `organizer/` and Protocol conventions: `MidiCommunicationDriver.panic`, `MidiService.panic_*`, `OrganService.panic_reset_registers`, startup group state)

- [ ] **Step 1: Update docs** concisely, matching the existing style.
- [ ] **Step 2: Run** `python -m pytest -q`. Expected: all PASS.
- [ ] **Step 3: Ask the user** how to commit, since their uncommitted work shares files with this change (options: one commit of everything, or `git add -p` for only this feature's hunks).
