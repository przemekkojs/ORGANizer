# Keyboard registrations and fixes: implementation plan

**Goal:** the five changes of the spec.
**Spec:** `docs/superpowers/specs/2026-12-31-keyboard-registrations-and-fixes-design.md`
**Execution:** native, task by task, test first, one commit per task (branch `feature/console-fixes`).

## Global constraints
- Profile version 16; new fields written only when not default.
- Stored divisionals and their MIDI assignments are kept in the files.
- All editions; user manual untouched.

## Review focus
- A recall or Set while 1..5 is active must not send or store the override.
- X with Crescendo on: Crescendo's voices keep sounding.
- A voice on two keyboards with different 1..5 active: it sounds if any ticks it.
- A removed voice leaves no id in the ticks; a profile with such an id loads.
- A pedal that sends outside its stored range is clamped, never wraps.

## Task 1: combinations X
`services/combination_controller.py` `cancel()`: select 0, release the General, `reset()`; no recall.
Test: with a stop stored in 0000, after `cancel()` every voice is off and `number == 0`.

## Task 2: registrations, model and services
- `OrganKeyboard.registrations: dict[int, list[int]]` (saved as `"registrations"`), runtime `registration: int | None`.
- `Voice.registration_enabled: bool | None` (runtime) comes before `general_enabled` in `drawn`.
- `OrganService.set_registration_voice(keyboard_id, number, voice_id, on)`,
  `set_keyboard_registration(keyboard_id, number | None)`, `clear_keyboard_registers(keyboard_id)`,
  `release_registrations()`. Component `organ_components/registrations.py`.
- A General or piston activation, Reset, Cancel and Panic release; recall and Set use the hand.
- Tests `tests/test_registrations.py`.

## Task 3: registrations, UI and MIDI
- Controls `midi_control_id("registration", keyboard_id, n)`, n 0..5, 6 = X; button controls.
- Console: `console-registration-<keyboard>-<n>` (0, X accent) instead of `console-divisionals-*`.
- Registers: `QCheckBox#voice-registration-<keyboard>-<voice>-<n>`.
- Remove divisional save/recall; keep model, serialization and assignment ids.

## Task 4: floating couplers
- Floating stops are fed by the keys of the coupled keyboard only (a second note tap
  beside the unison one; accessories keep unison). Recording playback included.
- `couple:all` aux switch "All keyboards".
- Tests: III/I coupled, floating on III: a key on I is silent, on III sounds; `couple:all` hears every keyboard.

## Task 5: CC range
- `ControllerObject.cc_min=0`, `cc_max=127`; incoming value scaled and clamped:
  `round((raw - min) * 127 / (max - min))`; the confirming echo stays raw.
- Cards: `controller-cc-min` left and `controller-cc-max` right of the slider.
- Scan: collects the CC's lowest and highest value until confirmed; refuses a span below 20.

## Task 6: full test run and own review of the diff.
