# MidiCommunicationDriver — status and resume notes

Written 2026-11-03 at a pause. Read this first, then the plan
(`2026-11-03-midi-communication-driver.md`) and the spec
(`../specs/2026-11-03-midi-communication-driver-design.md`).
Hardware findings: `../specs/2026-11-03-midi-mirror-findings.md`.

## Where things stand

- Branch: `feature/midi-communication-driver` (cut from `main` at `3e7a9ee`). Not pushed, no PR.
- Tasks 1–5 of 11 are done, reviewed and committed. Full suite: **243 passing**.
- Tasks 6–11 are not started.
- Execution method chosen: **subagent-driven** (fresh implementer per task, then a task review, fix rounds resumed on the same implementer, scoped re-review). Per-task scope was agreed with the user one task at a time ("continue Task N"), so stop after each task and ask unless told otherwise.
- The SDD ledger lives in `.superpowers/sdd/2026-11-03-midi-communication-driver/` (git-ignored scratch: `progress.md`, briefs, reports, review diffs). If it is gone, recover from `git log` and this file. Regenerate a brief with the skill's `task-brief PLAN N` script.

### Commits on the branch

| Task | Commits | Summary |
|---|---|---|
| 1 spike | `3e7a9ee`, `89e119c`, `b3d0f37` | `tools/capture_mirror.py` + findings doc (done live with real Hauptwerk) |
| 2 codec | `11acf7c` | `midi/messages.py`: `ControlKey`, `encode_note`, `encode_cc`, `decode` |
| 3 tracker | `4b4a7c3`, `fdda848` | `midi/confirmation.py`: `ConfirmationTracker`, policies, outcomes, tombstones |
| 4 engine skeleton | `b6f9e34`, `d7b7e82` | `midi/communication_driver.py`: two ports, input/output threads and queues, config migration |
| 5 routing | `dcff6a7`, `94f387c` | `on_input_message` hook, keyboard fast path, error isolation |

## What exists now (so Task 6 can build on it)

- `midi/messages.py` — `ControlKey(kind: "note"|"cc", channel 1-16, number)`; `decode()` returns `(key, value)`; notes: On=1, Off=0, **velocity ignored** (Note On velocity 0 is still on); `None` for status >= 0xF0, short, or other messages.
- `midi/confirmation.py` — `ConfirmationTracker(policy_for, clock, timeout=1.0)` with `request(key, value, previous, confirmers) -> Pending | None`, `confirm(confirmer, key, value, confirmers_of_key) -> list[Outcome]`, `drop_confirmer`, `expire`, `next_deadline`. Outcomes: `Apply`, `Timeout(rollback_to)`, `External(forward_to)`. Policies: `FifoPolicy` (notes), `LastValueWinsPolicy` (CC). Pure logic, no locking, no threads.
  - A mirror that matches no pending is `External` (even if other pendings exist for the key).
  - After `expire()` or after a CC pending is superseded, a **tombstone** absorbs the late mirror once (returns `[]`); a new `request()` for that key clears the tombstones.
- `midi/communication_driver.py` — `MidiCommunicationDriver(MidiDriver)`; kwargs `input_port_name="ORGANizer-Input"`, `output_port_name="ORGANizer-Output"`, `input_queue_size`, `output_queue_size`. Ports match by exact name after stripping rtmidi's trailing ` <digits>`. Input thread and output thread block on queues. `send_virtual_message()` enqueues (never drops; counts `output_overflow_count`). Input queue drops on full (counts `input_overflow_count`). `stop()` rejects new sends first, drains queues; `start()` drains too. A missing port is reported in `virtual_midi_status` (`input_port`/`output_port`) and the other side keeps working. Old configs naming the single `ORGANizer` port migrate to the two new names. `on_input_message` is a plain settable hook called on the input thread for every Input-port message, before listeners and `process_external_message`; each stage is individually try/except-isolated.
- `midi/driver.py` is untouched (the old single-port driver stays as the base class/shim until Task 10).
- `tests/fakes.py` was extended (names with/without index suffix; a pausable output port).

## Hardware findings that shape the remaining work (from real Hauptwerk + loopMIDI)

Hauptwerk listens on `ORGANizer-Output` and mirrors on `ORGANizer-Input`. Verified controls: note 60 on wire ch 14 (voices) and wire ch 11 (couplers), CC 7 on wire ch 11.
- Note On mirrors exactly (`9E 3C 64` -> `9E 3C 64`, ~3 ms). **Note Off comes back with velocity 127**, not 0, so matching must ignore velocity (already so).
- CC mirrors channel + controller + value exactly, ~20 ms latency.
- **Fast CC bursts are coalesced**: an unthrottled burst of 128–500 values returns only 1–3 mirrors; with ~1 ms spacing ~89% return, in order. The **final value was always mirrored**. Per-value CC confirmation would almost always fail; last-value-wins is necessary. The confirmation timeout must run from the *last* request of a key.
- Changes made inside Hauptwerk produce the same messages (user's statement, not captured by me).
- Not verified: final value mirrored under heavy multi-control mixed traffic.

## Remaining work (plan task numbers; full text in the plan)

### Task 6 — Confirmation integration in the engine (next; the core)
Files: `midi/communication_driver.py` (+ `midi/confirmation.py` only if a gap appears), new `tests/test_engine_confirmation.py`.
API per plan: `set_control_confirmers(resolver)`, `request_change(key, value, previous)`, `flush_controls(items)`, `set_callbacks(on_apply, on_timeout, on_external, on_error)`, kwarg `confirmation_timeout` (default 1.0 s), a timer thread waiting on a `threading.Condition` until `next_deadline()` (no polling). Host confirms via Input port; devices confirm via their own inputs. Wire the tracker to `on_input_message` and to device input.
Notes the implementer MUST be given (from earlier rulings/reviews):
- **Rollback echoes**: the previous-value messages the engine sends on timeout will be mirrored back; register them so they are not reported as `External` (e.g. tracker-level expected-rollback entries). Rollback is best-effort with no new confirmation round; send failures go to `on_error`.
- Callbacks are invoked from engine threads **outside** the engine lock; an exception in a callback is logged and the engine keeps running.
- A change that needs a missing/absent virtual port must fail fast through `on_error` instead of waiting for the timeout.
- Hauptwerk (the host) is never dropped from the awaiting set; a disconnected or input-less physical device is (`drop_confirmer`), and the pending completes if the awaiting set becomes empty.
- Input-port messages are matched on key + value only (never velocity).
- Tests to write (names from the plan): coupler applies only after device and host mirror; voice after host only; timeout leaves state unapplied; timeout sends previous value to endpoints that confirmed; external host change -> `on_external` and forwarded to device; disconnected device drops out and pending completes; late mirror after timeout does not apply; Note Off mirror does not confirm Note On; CC burst confirms only last value; rollback send failure logged and reported; callback exception does not stop engine; change needing a missing port fails fast.
- Fake clock injection for tests; the existing `ConfirmationTracker` takes `clock`.

### Task 7 — Acceptance benchmark
`tests/test_engine_benchmark.py`: zero loss at 1000 msg/s mixed traffic (~3 s), `output_overflow_count == 0`, ordering preserved; keyboard path p99 < 2 ms engine-internal over 5000 notes. If it fails, fix the engine, not the thresholds.

### Task 8 — Confirmer roles on assignments and profile migration
`MidiControlAssignment.host_confirms: bool` in `organizer/models/organ_objects.py`, serialization + validation, profile version bump, kind-based defaults for old profiles (couplers/swell/crescendo/general swell/voices True; generals/crescendo-active/combinations False). Update `tests/test_midi_assignments.py`, `tests/test_profiles.py`, golden profile test.

### Task 9 — App adapter and request/apply flow (widest task)
New `organizer/services/midi_components/engine_adapter.py` (`EngineAdapter(QObject)` with signals `change_applied`, `change_timed_out`, `external_change`, `midi_error`); `ControlKey` <-> `midi_control_id` mapping using CLAUDE.md protocol conventions; `OrganService` mutations become "request change, apply on callback"; silent (suppressed) updates with `flush` for per-control-group suppression. If it grows, split by control kind (voices; couplers + CC; generals/combinations) rather than expanding it.

### Task 10 — Remove echo heuristics and polling; switch app to the new engine
Delete the pending-echo windows in `organ_output.py`, the mirror echo window and `sync_control_outputs` in `assignments.py`, `MainWindow._poll_midi` output sync, `available_devices` name-pattern lists in `midi/driver.py`; `pulse_control_output` becomes request On+Off; app constructs `MidiCommunicationDriver`; remove the shim once nothing imports `MidiDriver` for the app.

### Task 11 — Docs
`README.md` (two loopMIDI ports and names, confirmation model, timeout/rollback), `midi/README.md` (engine API), `CLAUDE.md` (architecture/protocol notes; remove echo-window and `sync_control_outputs` mentions).

### After the last task
Final whole-branch review on the most capable model (review package over `3e7a9ee..HEAD`), pointing it at the deferred minors below; at most ONE fix wave; then use `superpowers:finishing-a-development-branch` (merge/PR is the user's call). Collect every `Ruling:` line below into the final message.

## Deferred minor findings (triage at final review)

- Task 2: `encode_note`/`encode_cc` do no range validation (channel 1–16, 0–127, bool); extra decode edge tests (pitch bend, `[0xF8,0,0]`, first byte < 0x80).
- Task 3: tombstones include already-confirmed confirmers (could be limited to still-awaiting); `drop_confirmer` leaves the dropped confirmer in tombstones (harmless).
- Task 4: overflow counters are unlocked; `stop()` racing a concurrent `start()` is unguarded; the stop/blocked-sender test also passes on the old code (race window not pinned; the `start()` drain is the safety net); `MidiDevice` callbacks still log and call listeners on the rtmidi thread (pre-existing; violates "callbacks only enqueue" for device input); the input queue drops on full (documented).
- Task 5: vestigial `None` slot in input-port queue items; stale `(origin "router")` wording in a comment near `communication_driver.py:340`; the router test cannot detect a real loopMIDI loopback (structural by ruling).

## Rulings made so far (with cost if wrong)

1. Work on branch `feature/midi-communication-driver`, not `main` — the process forbids `main` without consent. *Cost:* rename/merge the branch.
2. Any mirror that matches no pending is an `External` change even when other pendings exist for the key — spec wording. *Cost:* a delayed duplicate echo is reported as external.
3. A late mirror after a timeout (or after a CC pending was superseded) is swallowed once via a per-key tombstone, cleared on the next request for that key; no clock/timing window. *Cost:* a genuine external change with the same value from the same confirmer right after a timeout is lost once.
4. `midi/driver.py` left unmodified in Task 4 (subclass reuses it); the plan's "modify driver.py" lands in Task 10. *Cost:* none.
5. The router-origin tag was removed in Task 5; loop exclusion is structural (router sends reach physical device outputs only; the Output port is never read). *Cost:* a user wiring a device output into `ORGANizer-Input` in loopMIDI gets an undetected loop (same as before).

## How to resume

1. `git checkout feature/midi-communication-driver`, `python -m pytest -q` (expect 243 passed). Hauptwerk is **not** needed for Tasks 6–11 (fakes only); it is only needed to re-run `tools/capture_mirror.py` (`--note-test`, `--cc-test`, `--cc-burst`, with loopMIDI ports `ORGANizer-Input` / `ORGANizer-Output`).
2. Ask Claude to continue with Task 6 using the subagent-driven-development skill. It should: record BASE (`git rev-parse HEAD`), generate the brief with `task-brief`, dispatch an implementer (capable model for Tasks 6 and 9) including the Task 6 notes above, review via `review-package` + the task reviewer, loop fixes, append to the ledger.
3. Keep stopping after each task unless the user says to run on.
