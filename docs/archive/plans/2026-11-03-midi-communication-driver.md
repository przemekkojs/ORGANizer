# MidiCommunicationDriver Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the single self-echoing loopMIDI port with a two-port engine (`MidiCommunicationDriver`) that owns all MIDI I/O and changes app state only after the required endpoints confirm.

**Architecture:** A pure, Qt-free confirmation core (`midi/messages.py`, `midi/confirmation.py`) is built test-first, then wrapped by a threaded engine (`midi/communication_driver.py`) that reuses `MidiDevice`, `channel_mapping`, `couplers`, `MidiRouter`, `traffic`. `organizer/` switches from "mutate then send" to "request change, apply on callback" through a thin Qt adapter; the old echo-window code and `_poll_midi` sync are deleted.

**Tech Stack:** Python 3.11+, python-rtmidi, PySide6 (adapter only), pytest with `tests/fakes.py`.

**Spec:** `docs/superpowers/specs/2026-11-03-midi-communication-driver-design.md`

## Global Constraints

- `midi/` stays Qt-free; the engine lives in `midi/`, UI/model stay in `organizer/`.
- Virtual ports are exactly `ORGANizer-Input` (apps/devices -> ORGANizer) and `ORGANizer-Output` (ORGANizer -> devices/apps). Nothing is ever read back from the Output port.
- Confirmation = exact mirror: same channel, note/CC number and value; strict match on all three.
- Note Off ALWAYS means off, Note On ALWAYS means on; Note On velocity 0 is NOT off. Sent Note On velocity is 100 (Off: 0). Velocity is ignored when matching.
- No optimistic state; no timing-window echo heuristics.
- rtmidi callbacks only enqueue (no locks, logging, mapping). Dedicated input and output threads with blocking queues; no sleep polling.
- Output queue never drops or merges events; overflow is counted and reported.
- Unavailable confirmer (disconnected / no input) drops out of the awaiting set; Hauptwerk (host) never drops out.
- No transaction grouping: a combination recall is N independent pendings.
- On timeout: model unchanged AND previous value is sent (best-effort, no new confirmation round) to every endpoint that did confirm.
- CC: only the last value sent needs confirmation (pending replaced); policy is a swappable strategy. Other kinds: FIFO per key.
- Reserved channels: 12 couplers, 13 Combinations, 14/15 voices; 1-11 and 16 ordinary devices.
- Acceptance benchmark: zero loss at 1000 msg/s mixed traffic; keyboard path p99 < 2 ms engine-internal.
- Old configs naming the single `ORGANizer` port migrate to the two new names; no single-port fallback at runtime.
- Commits end with `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`.

## Review Focus

- Message with status >= 0xF0 or SysEx arriving on Input: must be forwarded/ignored without crashing the input thread (never matched as confirmation).
- Only one of the two virtual ports exists: `start()` reports which is missing (`virtual_midi_status`), continues, and a change needing the missing side fails fast instead of hanging until timeout.
- Confirmation arrives after timeout (late mirror): must not apply state; treated as an external change only if no rollback is in flight for that key, never silently resurrecting the rolled-back value.
- Confirmer disconnects while a pending is open: it drops from the awaiting set and the pending completes if the set is now empty.
- Exception in an app callback on an engine thread: logged, thread keeps running, later messages still processed.

---

### Task 1: Spike — capture real Hauptwerk/device mirror behaviour

**Files:**
- Create: `tools/capture_mirror.py`, `docs/superpowers/specs/2026-11-03-midi-mirror-findings.md`

**Interfaces:**
- Produces: written findings that later tasks treat as a contract check (does Hauptwerk mirror coupler Note On/Off, voice Note On/Off and CC exactly? with what delay? does it echo CC at all?).

- [ ] **Step 1: Write `tools/capture_mirror.py`** — standalone script (uses `rtmidi` + `midi.traffic.format_message` equivalents already in `midi/traffic.py`): opens `ORGANizer-Output` for sending and `ORGANizer-Input` for listening, sends one Note On/Off on channels 12, 14, 15 and one CC on a channel given by `--cc-channel`, prints each received message with seconds elapsed since the send.
- [ ] **Step 2: Run it against the user's real Hauptwerk** (user creates the two loopMIDI ports first). Run: `python tools/capture_mirror.py --cc-channel 1`
- [ ] **Step 3: Record findings** in the findings file: per message kind, mirrored exactly yes/no, delay. If any kind is NOT mirrored exactly, stop and take the divergence to the user before Task 4 (the confirmation contract depends on it).
- [ ] **Step 4: Commit** `docs: record MIDI mirror spike findings`.

### Task 2: Message codec and absolute note semantics

**Files:**
- Create: `midi/messages.py`
- Test: `tests/test_messages.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class ControlKey: kind: str; channel: int; number: int` (`kind` is `"note"` or `"cc"`; `channel` is 1-16 logical; `number` is note or CC number).
  - `encode_note(channel: int, note: int, enabled: bool) -> list[int]` (Off = `0x80|ch-1, note, 0`; On = `0x90|ch-1, note, 100`).
  - `encode_cc(channel: int, cc: int, value: int) -> list[int]`.
  - `decode(message: Sequence[int]) -> tuple[ControlKey, int] | None` returning `(key, value)`; for notes `value` is `1` for Note On and `0` for Note Off, velocity ignored, **Note On velocity 0 decodes to value 1**; returns `None` for any other message type (including status >= 0xF0 and truncated messages).

- [ ] **Step 1: Write failing tests** `test_note_on_is_always_on`, `test_note_off_is_always_off`, `test_note_on_velocity_zero_is_still_on` (`decode([0x93,5,0]) == (ControlKey("note",4,5),1)`), `test_encode_roundtrip_for_channels_1_to_16`, `test_cc_roundtrip`, `test_decode_ignores_sysex_and_truncated` (`decode([0xF0,1,2,0xF7]) is None`, `decode([0x90,5]) is None`).
- [ ] **Step 2: Run** `python -m pytest tests/test_messages.py -v` — expect FAIL (module missing).
- [ ] **Step 3: Implement** the signatures above in `midi/messages.py`.
- [ ] **Step 4: Run** the same command — expect PASS.
- [ ] **Step 5: Commit** `feat: add MIDI message codec with absolute note semantics`.

### Task 3: Confirmation core (pending store + policies)

**Files:**
- Create: `midi/confirmation.py`
- Test: `tests/test_confirmation.py`

**Interfaces:**
- Consumes: `ControlKey` from Task 2.
- Produces (pure logic, injected clock, no threads, no I/O):
  - `ConfirmerId = str` (`"host"` or a device id).
  - `@dataclass class Pending: key: ControlKey; value: int; previous: int | None; awaiting: set[ConfirmerId]; confirmed: set[ConfirmerId]; deadline: float`.
  - `class Outcome` variants as frozen dataclasses: `Apply(key, value)`, `Timeout(key, value, rollback_to: dict[ConfirmerId, int])`, `External(key, value, forward_to: set[ConfirmerId])`.
  - `class PendingPolicy(Protocol)`: `on_request(queue: deque[Pending], new: Pending) -> None` and `match(queue: deque[Pending]) -> Pending | None`.
  - `FifoPolicy` (notes) and `LastValueWinsPolicy` (CC: `on_request` clears the queue before appending).
  - `class ConfirmationTracker(policy_for: Callable[[ControlKey], PendingPolicy], clock: Callable[[], float], timeout: float = 1.0)` with methods `request(key, value, previous, confirmers: set[ConfirmerId]) -> Pending | None` (returns `None` when `confirmers` is empty = no pending, caller applies at once per spec "no confirmers"), `confirm(confirmer, key, value, confirmers_of_key: set[ConfirmerId]) -> list[Outcome]`, `drop_confirmer(confirmer) -> list[Outcome]`, `expire() -> list[Outcome]`, `next_deadline() -> float | None`.
- Behaviour: a mirror with value != pending value, or from a confirmer not in `awaiting`, is not a confirmation; with no pending for the key it yields `External`. `Timeout.rollback_to` maps each confirmer that already confirmed to `previous` (empty when `previous is None`).

- [ ] **Step 1: Write failing tests** with a fake clock: `test_single_confirmer_applies`, `test_all_confirmers_required` (host+device: Apply only after both), `test_wrong_value_is_not_confirmation`, `test_note_off_does_not_confirm_note_on`, `test_timeout_reports_rollback_only_to_confirmed` (device confirmed, host silent -> `Timeout.rollback_to == {"dev": previous}`), `test_fifo_per_key_two_in_flight_confirm_in_order`, `test_cc_last_value_wins_supersedes_earlier` (request 10 then 20; mirror 10 yields `[]`/External-free, mirror 20 yields `Apply(…,20)`), `test_policy_is_swappable` (custom per-value policy passed via `policy_for` keeps both CC values pending), `test_unavailable_confirmer_drops_out` (`drop_confirmer("dev")` completes a pending awaiting only it), `test_external_change_reports_forward_to_remaining` (`confirm` with no pending, `confirmers_of_key={"host","dev"}`, from `dev` -> `External(forward_to={"host"})`), `test_late_confirmation_after_expire_does_not_apply`, `test_no_confirmers_returns_none`.
- [ ] **Step 2: Run** `python -m pytest tests/test_confirmation.py -v` — expect FAIL.
- [ ] **Step 3: Implement** per the interfaces; per-key `deque[Pending]` in a dict; no locking (the engine serialises access).
- [ ] **Step 4: Run** the same command — expect PASS.
- [ ] **Step 5: Commit** `feat: add confirmation tracker with swappable pending policy`.

### Task 4: Engine skeleton — two ports, threads, queues, config migration

**Files:**
- Create: `midi/communication_driver.py`
- Modify: `midi/driver.py` (accept both port names; keep as shim), `midi/driver_config.py` (migration), `midi/__init__.py` (export), `tests/fakes.py` (fake ports addressable by name; helper to feed messages from a port)
- Test: `tests/test_communication_driver.py`

**Interfaces:**
- Consumes: `MidiDriver` internals (`_devices`, channel mapping, couplers, router) — the engine **subclasses** `MidiDriver` to reuse device registry/config/mapping rather than duplicating them, then replaces connection and message loops.
- Produces:
  - `class MidiCommunicationDriver(MidiDriver)` with ctor kwargs `input_port_name: str = "ORGANizer-Input"`, `output_port_name: str = "ORGANizer-Output"`, `input_queue_size: int = 10000`, `output_queue_size: int = 10000`.
  - `start()` / `stop()`; `virtual_midi_status` gains `input_port`/`output_port` booleans; a missing port is named in `virtual_midi_error` and the other side still works.
  - `send_virtual_message(message)` enqueues on the output queue (non-blocking, never drops; if full, `output_overflow_count` increments and the message is still delivered by blocking put on the output thread side — the *caller* path never blocks the rtmidi callback).
  - `output_overflow_count: int`, `input_overflow_count: int` properties.
  - Config: old `virtual_port_name == "ORGANizer"` loads as the two new names.

- [ ] **Step 1: Write failing tests** `test_opens_two_distinct_ports_by_name`, `test_sends_only_on_output_port_never_reads_it` (no `MidiIn` opened on the Output port name), `test_rtmidi_callback_only_enqueues` (callback thread does not call listeners; assert via a listener that records its thread name = engine input thread), `test_missing_input_port_reports_and_output_still_works`, `test_missing_output_port_reports_and_input_still_works`, `test_old_single_port_config_migrates`, `test_stop_joins_threads`.
- [ ] **Step 2: Run** `python -m pytest tests/test_communication_driver.py -v` — expect FAIL.
- [ ] **Step 3: Implement** the class: `queue.Queue` input queue fed by the rtmidi callback (`put_nowait`, overflow counter on `queue.Full`), one input thread blocking on `get()`, one output thread blocking on `get()` and calling the port; sentinel `None` for shutdown. `_find_virtual_port` matches by exact name.
- [ ] **Step 4: Run** `python -m pytest tests/test_communication_driver.py tests/test_driver.py -v` — expect PASS (existing driver tests unchanged).
- [ ] **Step 5: Commit** `feat: add MidiCommunicationDriver with two virtual ports`.

### Task 5: Keyboard fast path and external-message routing

**Files:**
- Modify: `midi/communication_driver.py`
- Test: `tests/test_communication_driver.py`

**Interfaces:**
- Consumes: Task 4 queues; `MidiDriver.process_device_message`, `process_external_message`.
- Produces: device messages are mapped to logical channels, sent to Output, and mirrored via the router (existing semantics, router mirror traffic tagged `origin="router"` and excluded from confirmation); Input-port messages are mapped to physical devices (existing `process_external_message` semantics) and also handed to the confirmation hook `on_input_message(message: list[int])` (set in Task 6; default no-op).

- [ ] **Step 1: Write failing tests** `test_device_keyboard_note_goes_to_output_port_in_logical_channel`, `test_device_message_is_mirrored_to_mapped_devices_via_router`, `test_input_port_message_reaches_mapped_device_output`, `test_router_mirror_traffic_is_never_passed_to_confirmation_hook`, `test_sysex_on_input_does_not_kill_thread` (then a later note still processed), `test_listener_exception_does_not_stop_input_thread`.
- [ ] **Step 2: Run** `python -m pytest tests/test_communication_driver.py -v` — expect FAIL on new tests.
- [ ] **Step 3: Implement** the input-thread dispatch: device messages -> `process_device_message`; Input-port messages -> `on_input_message` then `process_external_message`; wrap each dispatch in try/except that logs and continues.
- [ ] **Step 4: Run** same command — expect PASS.
- [ ] **Step 5: Commit** `feat: route keyboard and external traffic through engine threads`.

### Task 6: Confirmation integration in the engine

**Files:**
- Modify: `midi/communication_driver.py`, `midi/confirmation.py` only if a gap appears
- Test: `tests/test_engine_confirmation.py`

**Interfaces:**
- Consumes: `ConfirmationTracker` (Task 3), codec (Task 2).
- Produces on the engine:
  - `set_control_confirmers(resolver: Callable[[ControlKey], set[ConfirmerId]])` — app tells the engine which confirmers a key has.
  - `request_change(key: ControlKey, value: int, previous: int | None) -> None` — sends to all confirmers (host = Output port; device = its output endpoint), records pending; no confirmers -> immediate `on_apply`.
  - `apply_silently` is app-layer; engine exposes `flush_controls(items: Iterable[tuple[ControlKey, int, int | None]]) -> None` (= N `request_change` calls).
  - Callbacks set via `set_callbacks(on_apply: Callable[[ControlKey, int], None], on_timeout: Callable[[ControlKey, int], None], on_external: Callable[[ControlKey, int], None], on_error: Callable[[str], None])`.
  - Timeout default 1.0 s, kwarg `confirmation_timeout`. A dedicated timer thread waits on a `threading.Condition` until `next_deadline()` (no polling).
  - Host confirmation arrives on Input; device confirmation arrives on that device's input; both feed `ConfirmationTracker.confirm`.

- [ ] **Step 1: Write failing tests** (fake ports, fake clock injected): `test_coupler_applies_only_after_device_and_host_mirror`, `test_voice_applies_after_host_only`, `test_timeout_calls_on_timeout_and_state_not_applied`, `test_timeout_sends_previous_value_to_endpoints_that_confirmed`, `test_external_host_change_calls_on_external_and_forwards_to_device`, `test_disconnected_device_drops_out_and_pending_completes` (Review Focus), `test_late_mirror_after_timeout_does_not_apply` (Review Focus), `test_note_off_mirror_does_not_confirm_note_on_request`, `test_cc_burst_confirms_only_last_value`, `test_rollback_send_failure_is_logged_and_reported_via_on_error`, `test_callback_exception_does_not_stop_engine` (Review Focus), `test_change_needing_missing_port_fails_fast_via_on_error` (Review Focus).
- [ ] **Step 2: Run** `python -m pytest tests/test_engine_confirmation.py -v` — expect FAIL.
- [ ] **Step 3: Implement** `request_change` and tracker plumbing under one engine lock; callbacks are invoked from engine threads outside the lock.
- [ ] **Step 4: Run** `python -m pytest tests/test_engine_confirmation.py tests/test_communication_driver.py -v` — expect PASS.
- [ ] **Step 5: Commit** `feat: confirmation-based state changes in MidiCommunicationDriver`.

### Task 7: Acceptance benchmark

**Files:**
- Test: `tests/test_engine_benchmark.py`

**Interfaces:**
- Consumes: engine from Tasks 4-6.

- [ ] **Step 1: Write tests** `test_no_loss_at_1000_msgs_per_second_mixed` (feed 1000 msg/s of keyboard notes + CCs + coupler requests for ~3 s through fakes; assert every keyboard message and every non-superseded message reaches the Output fake in order, `output_overflow_count == 0`) and `test_keyboard_path_p99_under_2ms` (timestamp at enqueue and at Output fake send; p99 < 0.002 s over 5000 notes).
- [ ] **Step 2: Run** `python -m pytest tests/test_engine_benchmark.py -v` — if FAIL, profile and fix the engine (not the thresholds); expect PASS.
- [ ] **Step 3: Commit** `test: engine zero-loss and latency acceptance benchmark`.

### Task 8: Confirmer roles on assignments and profile migration

**Files:**
- Modify: `organizer/models/organ_objects.py` (`MidiControlAssignment`), `organizer/models/serialization.py`, `organizer/services/profile_validation.py`
- Test: `tests/test_midi_assignments.py`, `tests/test_profiles.py`, `tests/test_profile_golden.py`

**Interfaces:**
- Produces: `MidiControlAssignment.host_confirms: bool = False` (default derived from control kind in Task 9, stored explicitly); `to_dict` adds `"host_confirms"`; loading a profile without the key yields the kind-based default (couplers/swell/crescendo/general swell/voices True; generals/crescendo-active/combinations False). Profile format version bumped; old versions load.

- [ ] **Step 1: Write failing tests** `test_assignment_roundtrip_with_host_confirms`, `test_old_profile_without_host_confirms_loads_with_kind_default`, and update the golden profile test with a regenerated golden file only for the new key.
- [ ] **Step 2: Run** `python -m pytest tests/test_midi_assignments.py tests/test_profiles.py tests/test_profile_golden.py -v` — expect FAIL.
- [ ] **Step 3: Implement** field, (de)serialization and validation.
- [ ] **Step 4: Run** same command — expect PASS.
- [ ] **Step 5: Commit** `feat: add host confirmer role to MIDI control assignments`.

### Task 9: App adapter and request/apply flow

**Files:**
- Create: `organizer/services/midi_components/engine_adapter.py`
- Modify: `organizer/services/midi_service.py`, `organizer/services/midi_components/context.py`, `organizer/services/midi_components/organ_output.py`, `organizer/services/midi_components/assignments.py`, `organizer/services/organ_service.py` and relevant `organ_components/*` managers
- Test: `tests/test_midi_service.py`, `tests/test_organ_service.py`, `tests/test_midi_assignments.py`

**Interfaces:**
- Consumes: engine API from Task 6; confirmer roles from Task 8.
- Produces: `EngineAdapter(QObject)` in `engine_adapter.py` with Qt signals `change_applied(str control_id, int value)`, `change_timed_out(str control_id, int value)`, `external_change(str control_id, int value)`, `midi_error(str)`; maps `ControlKey` <-> `midi_control_id` and voice/coupler IDs using the protocol conventions in `CLAUDE.md` (voices: channel 14/15, note from voice ID; couplers: channel 12 slot notes). `OrganService` mutations for couplers, voices, swell/CC, generals, crescendo-active and combination buttons become `request_change`; model state is set in the `change_applied` / `external_change` slot. Controls with no confirmers and Keyboards stay model-only / fast path. `OrganService.set_*_silently` + `flush_suppressed(group)` implement spec "silent updates" (per-control-group suppression flag held in the app layer).

- [ ] **Step 1: Write failing tests** `test_voice_toggle_requests_change_and_state_unchanged_until_apply`, `test_voice_state_applied_on_change_applied_signal`, `test_timeout_leaves_state_and_emits_error`, `test_external_hauptwerk_voice_change_updates_state`, `test_silent_update_sends_nothing_and_flush_sends_difference_through_confirmation`, `test_combination_recall_creates_independent_requests_and_partial_failure_keeps_confirmed_ones`, `test_manual_voice_while_general_active_is_model_only`.
- [ ] **Step 2: Run** `python -m pytest tests/test_midi_service.py tests/test_organ_service.py tests/test_midi_assignments.py -v` — expect FAIL.
- [ ] **Step 3: Implement** the adapter and rewire `OrganService`/`MidiService`; Qt signal emission from engine threads uses queued connections. Keep private names tests use on the facades (per `CLAUDE.md`).
- [ ] **Step 4: Run** same command — expect PASS.
- [ ] **Step 5: Commit** `feat: apply organ state changes only after engine confirmation`.

### Task 10: Remove echo heuristics and polling; switch app to the new engine

**Files:**
- Modify: `organizer/services/midi_components/organ_output.py` (delete `_pending_*_echoes`, `_consume_*`, `_prune_*`), `organizer/services/midi_components/assignments.py` (delete `_record_echo`, `_forget_echo`, `_is_mirror_echo`, `sync_control_outputs`), `organizer/services/midi_service.py`, `organizer/ui/main_window.py` (`_poll_midi`, `_sync_control_outputs`), `organizer/ui/panels/combinations_panel.py:449`, `midi/driver.py` (remove `available_devices` name-pattern lists; drop shim once nothing imports `MidiDriver` for the app), `midi/__init__.py`
- Test: existing suite plus `tests/test_main_window_smoke.py`

**Interfaces:**
- Consumes: Task 9 adapter. App constructs `MidiCommunicationDriver`; `MidiService.pulse_control_output` becomes `request_change` On+Off for `combination_controls()` IDs; the `_poll_midi` timer no longer calls `sync_control_outputs`.

- [ ] **Step 1: Write failing tests** `test_available_devices_hides_both_virtual_ports_by_exact_name`, `test_no_echo_window_state_remains` (assert the removed attributes are gone via `hasattr`), `test_main_window_poll_does_not_sync_outputs`, `test_combination_button_pulses_via_engine`.
- [ ] **Step 2: Run** `python -m pytest -v` — expect the new tests FAIL.
- [ ] **Step 3: Implement** deletions and wiring; `available_devices` filters exactly the two configured port names.
- [ ] **Step 4: Run** `python -m pytest -v` — expect all PASS.
- [ ] **Step 5: Commit** `refactor: remove echo windows and output polling in favour of engine`.

### Task 11: Docs

**Files:**
- Modify: `README.md`, `midi/README.md`, `CLAUDE.md`

- [ ] **Step 1: Update docs**: two loopMIDI ports and their names (setup instructions replace the single `ORGANizer` port), confirmation model table, timeout/rollback behaviour, `MidiCommunicationDriver` API in `midi/README.md`, architecture and protocol notes in `CLAUDE.md` (remove references to echo windows and `sync_control_outputs`).
- [ ] **Step 2: Run** `python -m pytest -q` — expect all PASS.
- [ ] **Step 3: Commit** `docs: describe two-port confirmation-based MIDI engine`.

---

## Self-Review Notes

- Spec coverage: two ports (T4), mapped forward + mirror (T5), Hauptwerk sync (T5/T6/T9), confirmation table + timeout + rollback + FIFO + CC strategy (T3/T6), unavailable confirmer (T3/T6), absolute note semantics (T2), silent updates (T9), performance and benchmark (T4/T7), reuse/drop (T4/T10), assignment roles + migration (T4/T8), spike (T1), loop exclusion (T5). Hauptwerk-never-drops is in T6 via the resolver (host never passed to `drop_confirmer`).
- Task 9 is the widest; if its tests expose more than the listed manager changes, split per control kind (voices, couplers+CC, generals/combinations) rather than expanding the task.
