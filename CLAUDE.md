# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

```powershell
python -m pip install -r requirements.txt   # python-rtmidi, PySide6, pytest (Python 3.11+)
python -m organizer.main                     # run the Qt app (also: python main.py)
python -m pytest                             # all tests
python -m pytest tests/test_router.py::test_name   # single test
```

Tests use fakes (`tests/fakes.py`) in place of `rtmidi`, so no MIDI hardware is needed. Running the app requires a loopMIDI port named `ORGANizer` (if absent, `driver.start()` records `virtual_midi_error` and continues with physical devices only).

## Architecture

Two top-level packages with a one-way dependency: `organizer` (Qt app) depends on `midi` (no Qt, reusable library). Both have a README-level description; the root `README.md` documents user-facing behaviour and `midi/README.md` the library API.

### `midi/` — MIDI layer
- `MidiDriver` (`driver.py`) owns the shared virtual input/output (loopMIDI `ORGANizer` port), registers `MidiDevice`s to logical channels (1–16 in the API, 0–15 on the wire), and persists config via `ConfigStore` (`config.py`, JSON). Config load/save, channel mapping and coupler logic live in plain-function modules taking the driver as first arg: `driver_config.py`, `channel_mapping.py` (strategies), `couplers.py`; `MidiDriver` delegates to them. `midi/` stays Qt-free.
- `MidiDevice` (`device.py`) wraps physical input and output endpoints that are enumerated/connected **independently** (`input_connected` / `output_connected`). RtMidi has no hardware IDs, so endpoints are matched by name (+ duplicate-occurrence); runtime port indices are never persisted.
- `MidiRouter` (`router.py`/`route.py`) forwards between physical devices; organ couplers are separate: `driver.set_channel_couplers()` emits on the virtual port only, directionally (A/B plays B on B and A, not vice versa).
- `constants.py` holds reserved channels: 12 = couplers, 13 = Combinations device, 14/15 = voices.

### `organizer/` — application
- `models/organ_objects.py`: dataclasses (keyboards, couplers, voices, controllers, generals/swell, combination presets, crescendo stages, MIDI control assignments). Voices and couplers are referenced by **stable IDs** (voices: global registry of up to 256; couplers: persistent per-keyboard slots, max 6 keyboards) — never by position — so combinations/crescendo configs survive renames and add/remove.
- MIDI control assignments (`OrganState.midi_assignments`, keyed by `midi_control_id(kind, *parts)`) live in the profile state; `MidiService._emit_assignment_message` dispatches Note On/Off to `OrganService.set_midi_control_state` and `mirror_input_message` echoes to the source device (short echo window prevents loops).
- App-to-device feedback: `MainWindow._poll_midi` calls `MidiService.sync_control_outputs(states)` each tick, which sends Note On/Off for changed assigned controls to their listed devices (never for "any device" assignments); `pulse_control_output` does Note On+Off for one-shot Combination buttons (`combination_controls()` IDs).
- `MidiService._owning_profile_id` maps an input-only device (what a scan hears) to the device profile that pairs its input with an output; assignments, registration, feedback and mirroring resolve through it so output goes to the paired port.
- `midi/traffic.py` formats and logs every MIDI message (logger `midi.traffic`: RX/TX/ROUTE lines) from `MidiDevice`, `MidiDriver`, `MidiRouter` and the Scan listener; `organizer.main.configure_logging` enables console output.
- Facade + components pattern: the large classes (`OrganService`, `MidiService`, `MainWindow`, `MidiDriver`) stay as thin facades so imports and the **private names tests use stay on the facades**; logic lives in component modules that share a context object and never import the facade.
- `services/organ_service.py` (`OrganService` facade) delegates to `services/organ_components/`: `OrganContext` (`context.py`), `helpers.py`, and managers for `generals`, `keyboards` (+couplers), `voices`, `controllers`, `midi_assignments`, `combinations`, `crescendo`, `profiles`. Combines user and Crescendo contributions to voice/coupler state, applies combinations, legacy migration. Sends Note On/Off only when combined state changes.
- `services/midi_service.py` (`MidiService` facade) bridges `OrganService` and the `midi` driver via `services/midi_components/`: `MidiContext` (shared lock/driver/state), `jobs.py` (Qt tasks; driver and scans run **off the UI thread**), `helpers.py`, `ChannelPlanner` (channels), `OrganOutput` (organ state output, send thread, echo tracking), `EndpointManager` (endpoint config/connection/registration), `DeviceScanner` (scans, input-only pairing), `AssignmentFeedback` (assignments).
- `services/profile_store.py`: `ProfileStore` facade for versioned per-profile JSON files under `~/.organizer/profiles` (combination sets store all 10,000 slots 0000–9999 in separate files; plus named Crescendo configs). File I/O in `profile_io.py`, validation in `profile_validation.py`. Legacy `~/.organizer/organizer.json` is retained; MIDI backend settings live in `midi-backend.json` beside it. `models/serialization.py` holds the dict (de)serialization helpers split out of `organ_objects.py`.
- `ui/main_window.py` (`MainWindow`) inherits panel **mixin classes** from `ui/panels/` (`voices_panel`, `generals_panel`, `keyboards_panel`, `controllers_panel`, `crescendo_panel`, `combinations_panel`, `profiles_panel`); panels use the window's state/widgets via `self`, so methods stay callable as `MainWindow` methods. Also `ui/dialogs/` and `ui/widgets/` (crescendo/generals matrices, device combo).

### Protocol conventions (easy to get wrong)
- Voice toggle = Note On/Off on logical channel 14 or 15, note derived from the voice ID; incoming host messages on those channels update the toggle.
- Coupler notes on channel 12: block of 21 per destination slot; per source slot unison, super, sub in that order.
- Ordinary devices use channels 1–11 and 16; 12–15 are reserved.
- Recalling a combination overrides Crescendo's current contributions so the stored on/off state is applied exactly.

## Notes
- `.prompts/` contains saved prompt text files, not code.
