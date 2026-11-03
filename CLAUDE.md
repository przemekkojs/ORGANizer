# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

```powershell
python -m pip install -r requirements.txt   # python-rtmidi, PySide6, pytest (Python 3.11+)
python -m organizer.main                     # run the Qt app (also: python main.py)
python -m pytest                             # all tests
python -m pytest tests/test_router.py::test_name   # single test
```

Tests use fakes (`tests/fakes.py`) in place of `rtmidi`, so no MIDI hardware is needed. Running the app requires two loopMIDI ports, `ORGANizer-Input` (apps -> ORGANizer) and `ORGANizer-Output` (ORGANizer -> apps); Hauptwerk must mirror every control message back exactly. If a port is absent, `driver.start()` records `virtual_midi_error` and continues with the other/physical devices.

## Architecture

Two top-level packages with a one-way dependency: `organizer` (Qt app) depends on `midi` (no Qt, reusable library). Both have a README-level description; the root `README.md` documents user-facing behaviour and `midi/README.md` the library API.

### `midi/` — MIDI layer
- `MidiDriver` (`driver.py`) is the base: registers `MidiDevice`s to logical channels (1–16 in the API, 0–15 on the wire), and persists config via `ConfigStore` (`config.py`, JSON). Config load/save, channel mapping and coupler logic live in plain-function modules taking the driver as first arg: `driver_config.py`, `channel_mapping.py` (strategies), `couplers.py`; `MidiDriver` delegates to them. `midi/` stays Qt-free. The app uses its subclass `MidiCommunicationDriver` (`communication_driver.py`, the **engine**): two loopMIDI ports (the Output port is never read, so no self-echo), rtmidi callbacks only enqueue, one input thread, one output thread (blocking queues, counted overflow) and one timer thread. Old single-port `ORGANizer` configs migrate to the two names.
- Confirmation: `request_change(key, value, previous)` sends to every confirmer (`"host"` = Hauptwerk, or device IDs from the resolver set by `set_control_confirmers`) and state changes only after all mirror the exact message; `on_apply` / `on_timeout` (1 s; previous value sent to those that did confirm) / `on_external` (mirror with no pending: forwarded to the other confirmers) / `on_error` come via `set_callbacks` on engine threads. `send_unconfirmed` and rollbacks register an expected echo instead of a pending. Pure logic is `confirmation.py` (`ConfirmationTracker`, FIFO for notes, last-value-wins for CC); the codec is `messages.py` (`ControlKey`, absolute Note On = 1 / Note Off = 0, velocity ignored). The host is never dropped; devices without an input/output drop out.
- `MidiDevice` (`device.py`) wraps physical input and output endpoints that are enumerated/connected **independently** (`input_connected` / `output_connected`). RtMidi has no hardware IDs, so endpoints are matched by name (+ duplicate-occurrence); runtime port indices are never persisted.
- `MidiRouter` (`router.py`/`route.py`) forwards between physical devices; organ couplers are separate: `driver.set_channel_couplers()` emits on the virtual port only, directionally (A/B plays B on B and A, not vice versa).
- `constants.py` holds reserved channels: 12 = couplers, 13 = Combinations device, 14/15 = voices.

### `organizer/` — application
- `models/organ_objects.py`: dataclasses (keyboards, couplers, voices, controllers, generals/swell, combination presets, crescendo stages, MIDI control assignments). Voices and couplers are referenced by **stable IDs** (voices: global registry of up to 256; couplers: persistent per-keyboard slots, max 6 keyboards) — never by position — so combinations/crescendo configs survive renames and add/remove.
- MIDI control assignments (`OrganState.midi_assignments`, keyed by `midi_control_id(kind, *parts)`) live in the profile state; `MidiService._emit_assignment_message` dispatches Note On/Off to `OrganService.set_midi_control_state`, except for controls the engine applies itself (voice, coupler, general, controller-active, controller-value) when the device is a confirmer.
- Request/apply flow: `OrganService` mutations do not change state directly; they call the change requester (`EngineAdapter`, `services/midi_components/engine_adapter.py`), which maps control IDs to `ControlKey`s and confirmer sets (`build_routes`; protocol routes win, collisions are reported via `midi_error`) and calls `request_change`. Engine callbacks are queued onto the adapter's Qt thread as `change_applied` / `change_timed_out` / `external_change` / `midi_error`, which call `OrganService.apply_midi_change` / `midi_change_timed_out`. A control with no confirmers is model-only. `pulse_control_output` requests On then Off for one-shot Combination buttons (`combination_controls()` IDs). `ChangeRequestManager` (`organ_components/requests.py`) tracks request origins (user, recall, flush, derived).
- Silent updates: `set_voice_enabled_silently` / `set_coupler_silently` / `suppress(group)` change the model without sending (a manual voice/coupler under an active General); `flush_suppressed(group)` later sends the differences through the normal flow. Generals are exclusive on every path: the replaced General's Off goes to its confirmers with `EngineAdapter.notify_off` (`send_unconfirmed`, no timeout). Voice/coupler assignments whose key differs from the protocol key get unconfirmed state feedback (`AssignmentFeedback.send_state_feedback`, velocity 127; a small expected-echo memory with an injectable clock, because the engine cannot track a key it does not send). Confirmer rule: an assigned device whose profile has a MIDI OUT configured (`MidiService._device_has_output`) is always a confirmer; one without an OUT is neither awaited nor sent to. A CC or Note On/Off from a confirming device (control it confirms, nothing pending) becomes an engine request (notes with `previous` = opposite, so a host timeout reverts the device); from a device without an OUT it is applied model-only. Derived (Crescendo/General) timeouts restore the previous effective state. Routes are cached in one immutable `_Routes` snapshot, rebuilt on a structure fingerprint change or `invalidate()`. Voices leaving the model are released with `MidiService.release_voice` (`send_unconfirmed` to the host).
- `MidiService._owning_profile_id` maps an input-only device (what a scan hears) to the device profile that pairs its input with an output; assignments, registration and feedback resolve through it so output goes to the paired port.
- `midi/traffic.py` formats and logs every MIDI message (logger `midi.traffic`: RX/TX/ROUTE lines) from `MidiDevice`, the drivers, `MidiRouter` and the Scan listener; `organizer.main.configure_logging` enables console output.
- Facade + components pattern: the large classes (`OrganService`, `MidiService`, `MainWindow`, `MidiDriver`) stay as thin facades so imports and the **private names tests use stay on the facades**; logic lives in component modules that share a context object and never import the facade.
- `services/organ_service.py` (`OrganService` facade) delegates to `services/organ_components/`: `OrganContext` (`context.py`), `helpers.py`, and managers for `generals`, `keyboards` (+couplers), `voices`, `controllers`, `midi_assignments`, `combinations`, `crescendo`, `profiles`. Combines user and Crescendo contributions to voice/coupler state, applies combinations, legacy migration. Sends Note On/Off only when combined state changes.
- `services/midi_service.py` (`MidiService` facade) bridges `OrganService` and the `midi` driver via `services/midi_components/`: `MidiContext` (shared lock/driver/state), `jobs.py` (Qt tasks; driver and scans run **off the UI thread**), `helpers.py`, `ChannelPlanner` (channels), `OrganOutput` (organ state output, send thread), `EndpointManager` (endpoint config/connection/registration), `DeviceScanner` (scans, input-only pairing), `AssignmentFeedback` (assignments, state feedback), `EngineAdapter` (`engine_adapter.py`). `MidiService` builds a `MidiCommunicationDriver` and `attach_engine`s it.
- `services/profile_store.py`: `ProfileStore` facade for versioned per-profile JSON files under `~/.organizer/profiles` (combination sets store all 10,000 slots 0000–9999 in separate files; plus named Crescendo configs). File I/O in `profile_io.py`, validation in `profile_validation.py`. Legacy `~/.organizer/organizer.json` is retained; MIDI backend settings live in `midi-backend.json` beside it. `models/serialization.py` holds the dict (de)serialization helpers split out of `organ_objects.py`.
- `ui/main_window.py` (`MainWindow`) inherits panel **mixin classes** from `ui/panels/` (`voices_panel`, `generals_panel`, `keyboards_panel`, `controllers_panel`, `crescendo_panel`, `combinations_panel`, `profiles_panel`); panels use the window's state/widgets via `self`, so methods stay callable as `MainWindow` methods. Also `ui/dialogs/` and `ui/widgets/` (crescendo/generals matrices, device combo).

### Protocol conventions (easy to get wrong)
- Voice toggle = Note On/Off on logical channel 14 or 15, note derived from the voice ID; incoming host messages on those channels update the toggle.
- Coupler notes on channel 12: block of 21 per destination slot; per source slot unison, super, sub in that order.
- Ordinary devices use channels 1–11 and 16; 12–15 are reserved.
- Recalling a combination overrides Crescendo's current contributions so the stored on/off state is applied exactly.

### Configuring confirming devices
- A device confirms **iff its profile has a MIDI OUT** (`MidiService._device_has_output`). Pair input and output manually in MIDI > Manage MIDI Device Endpoints; similarly named endpoints are never auto-paired.
- A confirming device must mirror every message it receives exactly within 1 s, or the change times out and the previous value is sent back to the confirmers that did echo. A device with no OUT is never awaited or sent to (use this for CC-only keyboards).
- The host is always sent voice/coupler changes, but only awaited when the assignment has "Receive host confirmation" (`host_confirms`, off by default). Otherwise the change applies as soon as the awaited device confirmers (if any) mirror it, and the host's echo is absorbed (`set_unawaited_confirmers`).
- A voice/coupler assignment confirms only when its channel/note equal the protocol channel/note; otherwise the device just gets unconfirmed state feedback. "Any connected device" assignments send nothing.

## Notes
- `.prompts/` contains saved prompt text files, not code.
