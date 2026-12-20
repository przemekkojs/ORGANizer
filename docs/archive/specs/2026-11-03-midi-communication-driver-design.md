# MIDICommunicationDriver — design

## Intent
Today a single loopMIDI port `ORGANizer` is opened as both output and input
(`midi/driver.py` `_connect_loopmidi_port`). Everything the app sends to
Hauptwerk loops back into its own input, so an echo cannot be told from a real
reply; `OrganOutput` papers over it with 2 s "pending echo" windows and
`assignments.py` with a mirror echo window. State is also updated before any
device confirms it.

Goal: one coherent MIDI engine (`MidiCommunicationDriver`) that owns all MIDI
I/O. The rest of the app only prepares messages; the engine sends them,
receives from outside and tells the app what to update. State changes only
after the required endpoints confirm.

## Goals
1. Two virtual loopMIDI ports: `ORGANizer-Input` (apps/devices -> ORGANizer)
   and `ORGANizer-Output` (ORGANizer -> devices/apps). No self-echo.
2. Physical device messages are mapped to logical channels and forwarded to
   the Output port; the same messages are mirrored back to mapped devices
   via MIDI routing (existing router semantics).
3. Messages from other apps (Hauptwerk) arriving on the Input port are
   handled; changes made in Hauptwerk synchronise the app.
4. Confirmation-based synchronisation (below).
5. No lost messages; keyboard path is very fast.
6. Develop test-first (fakes in `tests/fakes.py`); this spec's tables are the
   test contract.

## Non-goals / anti-goals
- No optimistic state: a change without confirmation must never alter state.
- No timing-window echo heuristics.
- No Qt in `midi/`; the engine lives in `midi/`, UI/model stay in `organizer/`.

## Confirmation model
One mechanism, configured per control. A control has a set of *confirmers*
(endpoints: Hauptwerk "host" on the Input/Output ports, or physical devices).

| Control | Confirmers | State change |
|---|---|---|
| Couplers | physical device(s) AND Hauptwerk | after ALL confirm |
| Swell, Crescendo, General Swell (CC) | physical device(s) AND Hauptwerk | after ALL confirm; last-sent value only (see CC) |
| Voices | Hauptwerk only | after Hauptwerk confirms |
| Generals (active), Crescendo Active, Combinations | assigned physical device(s) only | after they confirm |
| Keyboards | none | fast path, no pending |
| Controls with no confirmers (e.g. manual voice while General active) | none | model only, nothing sent |

Flow: app requests change -> engine sends to all confirmers, records `pending`
(key = kind/channel/note-or-cc, expected value, awaiting set, deadline) ->
confirmations arrive on Input (or device inputs) -> when the awaiting set is
empty the engine reports "apply value" to the app. Timeout: state stays old,
engine reports `timeout`, UI shows an error.
Message from a confirmer with no matching pending = external change: engine
reports "apply value" and sends it to the remaining confirmers of that control.
Several in-flight changes for one key: FIFO per key (builder may refine).

### CC (continuous) — decision with a caveat
Only the confirmation of the last value sent is required; intermediate values
are superseded (the pending for a key is replaced). The user warns this may
prove unstable, so the pending/coalescing policy must be a swappable strategy
(per-value confirmation implementable without touching callers).

## Performance requirements
- rtmidi callbacks only enqueue (no locks, logging or mapping inside).
- Dedicated input and output threads with blocking queues; no sleep polling
  (replaces the 5 ms loop in `_process_messages`).
- Output queue never drops or merges events (CC supersession is only the
  pending-confirmation logic above); overflow is counted and reported.
- Keyboard path: input queue -> channel map -> Output port + mirror, no
  confirmation logic, no UI-thread hops. A latency/loss benchmark test is part
  of acceptance.

## Reuse / drop
Keep: `MidiDevice`, `ConfigStore`, `channel_mapping`, `couplers`, `traffic`,
`constants`, `MidiRouter` (+mirror), profile store, model IDs, services facade
pattern. Rework: `MidiDriver` -> engine with two ports. Drop: pending-echo
windows in `organ_output.py`, mirror echo window in `assignments.py`,
`sync_control_outputs` polling from `MainWindow._poll_midi`, virtual-name
pattern lists in `available_devices`.
Extend: `MidiControlAssignment` (`device_ids`) gets confirmer roles
(host vs devices); existing profiles/config migrate (old single port name).

## Decisions confirmed by the user
- **Confirmation = exact mirror**: the confirmer sends back the same message
  (same channel, note/CC number, value). Match is strict on all three. This
  is the user's stated contract with Hauptwerk and devices (not yet verified
  against a real Hauptwerk -> first plan task is a short spike/log capture).
- **Unavailable confirmer** (device disconnected or without input) drops out
  of the awaiting set; the change passes after the remaining confirm.
- **No transaction grouping**: a combination recall is N independent pendings;
  each confirms or fails on its own.
- **Adjust-to-all rollback**: if any confirmer does not confirm before the
  deadline, the model stays unchanged AND the engine sends the previous value
  to every endpoint that did confirm, so all endpoints end on one state.

- **Note semantics are absolute**: Note Off ALWAYS means off/disable and Note
  On ALWAYS means on/enable, never the reverse, for every control kind. Note On
  with velocity 0 is NOT treated as off (user's rule); the encoder/decoder and
  matcher must never invert or reinterpret them. Test-first: table tests for
  every control kind in both directions.
- **Silent (suppressed) updates**: a UI control can be updated in the model
  and UI without sending any MIDI (e.g. a manual voice while a General is
  active). No pending is created. When that part of the interface becomes
  active again, the engine sends the then-current state of the suppressed
  controls (the difference from the last confirmed/sent state) through the
  normal confirmation flow. Suppression is a per-control-group state of the
  app layer; the engine only exposes "apply without sending" and "flush
  controls now".

## My calls (builder may refine; flagged for review)
- Velocity on Note On is 100 as today; velocity is ignored for matching Note
  On/Off, only the on/off meaning counts (the Note On velocity 0 case above is
  therefore explicitly out of the contract).
- Rollback messages are best-effort, sent without a new confirmation round;
  failures are logged and surfaced as an error.
- Engine -> app interface: callbacks from engine threads (apply / timeout /
  rollback); a thin adapter in `organizer/` turns them into Qt signals.
  `OrganService` mutations become "request change", state applied on callback.
- `MidiCommunicationDriver` is a new class; `MidiDriver` stays as a thin shim
  during migration, then is removed. Old configs naming the single `ORGANizer`
  port migrate to the two new names; no single-port fallback at runtime.
- Loops are excluded by construction: nothing is read back from the Output
  port; router mirror traffic is tagged with its origin and never counts as
  confirmation or external change.
- Hauptwerk presence cannot be detected from a port, so it never drops out of
  the awaiting set; with Hauptwerk absent its controls time out and roll back.
- Acceptance benchmark numbers (to be fixed in the plan): zero loss at
  1000 msg/s mixed traffic; keyboard path p99 below 2 ms engine-internal.

## Open for the builder
Exact timeout values, queue sizes, FIFO policy, threading primitives, module
split, config schema/migration details, behaviour when only one of the two
virtual ports exists (driver should report which is missing and continue).
