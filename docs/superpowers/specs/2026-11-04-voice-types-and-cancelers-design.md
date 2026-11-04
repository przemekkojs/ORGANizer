# Voice types, footage and Reed/Mixture cancelers — design

Date: 2026-11-04 · Branch: `console-tab`

## Intent

Voices are currently just a name. Real pipe-organ stops have a **type** and a
**footage**, and organs have **cancelers** ("Reeds off", "Mixtures off") that
silence a whole class of stops without the player losing their registration.
This change makes voices carry type + footage, displays and sorts them the way
an organist expects, and adds per-keyboard and general Reed/Mixture cancelers
in the Registers tab and the Console tab, assignable to MIDI controls.

## Goals

1. Voice add/edit dialog: name (text), type (dropdown), footage (optional).
2. Uniform display `Name Footage'` everywhere a voice is labelled.
3. Deterministic sort of voices within each keyboard (section).
4. Reed and Mixture cancelers: one pair per keyboard + one general pair.
5. Cancelers are MIDI-assignable controls with state feedback to the physical
   device; nothing is sent to (or awaited from) Hauptwerk for the canceler
   control itself.
6. Per-voice read-only "cancelled" indication in Registers and Console.

## Non-goals

- No migration of existing profiles (user's test profiles are disposable).
  Old files must still **load without errors**; voices missing the new fields
  default to type *Principal*, no footage. Profile files are not deleted.
- No QSS/visual styling work. UI must just be simple, use object names for
  later QSS, and be touch-friendly in the Console.
- Cancelers are **not** stored in combinations, Generals or Crescendo stages.

## Anti-goals (would be a failure even if it "works")

- A canceler changing the hand-register toggle (`Voice.enabled`) of a voice.
- A cancelled voice sounding in Hauptwerk via any path (hand register,
  General, Crescendo, combination recall, external host message).
- Sending canceler control messages to the Hauptwerk host.

## Data model

### Voice type

`VoiceType` enum (string values persisted): `flute`, `string`, `principal`,
`mixture`, `reed`. UI labels: "Flue – Flute", "Flue – String",
"Flue – Principal", "Mixture", "Reed". Sort order is the enum order above
(flutes → strings → principals → mixture → reed).

`Voice` gets `voice_type: VoiceType = PRINCIPAL` and `footage: str | None = None`.

### Footage

- Input is free text, optional. Accepted forms (whitespace trimmed, a single
  trailing `'` optional): whole number `8`, mixed fraction `2 2/3`, plain
  fraction `1/2`. Regex (my call):
  `^\d+(\s+\d+/\d+)?'?$|^\d+/\d+'?$`. Anything else (e.g. `IV`) is rejected
  with a validation message; rank counts belong in the name ("Mixtur IV").
- Stored normalised **without** the `'`, single spaces (`"2 2/3"`).
- Display adds exactly one `'`: `8'`, `2 2/3'`.
- Numeric value for sorting: `2 2/3` → 2.6667 (use `fractions.Fraction`).

### Display label

One helper (e.g. `voice_label(voice)` in `organizer/ui/labels.py` or the
models package so services can use it too) returns `"Principal 8'"` or just
`"Principal"` when no footage. Every place that currently shows `voice.name`
uses it: Registers tab, Console, Generals matrix, Crescendo matrix,
combinations, engine route labels / error messages, MIDI assignment dialogs.

### Sort

Within each keyboard, voices are always displayed sorted by:
1. footage numeric value **descending** (16' before 8' before 2 2/3'); voices
   without footage last;
2. type in enum order;
3. name, case-insensitive A–Z (then voice_id as a final stable tiebreak — my
   call).

Sorting is a display concern: `keyboard.voice_ids` storage order and voice
IDs are unchanged (IDs stay stable; MIDI notes derive from IDs).
`voices_for_keyboard` may return the sorted list so all callers agree.

### Canceler state

Per profile (`OrganState`), persisted with the profile (my call):
- `general_reed_off: bool`, `general_mixture_off: bool`
- per keyboard: `OrganKeyboard.reed_off: bool`, `OrganKeyboard.mixture_off: bool`

Naming in UI: "Reeds off" / "Mixtures off" (checked = canceler engaged).

A voice is **cancelled** when
`(type == reed and (general_reed_off or any containing keyboard.reed_off))`
or the same for mixture. Flute/string/principal voices are never cancelled.
A voice on several keyboards is cancelled if *any* of them cancels it.
The general canceler therefore always wins over the keyboard one (it is an OR;
there is no keyboard-level "un-cancel").

## Behaviour

### Effective (sounding) state

Today `Voice.is_enabled` combines hand register / General / Crescendo and is
what gets sent to Hauptwerk. Introduce a **sounding** state:

`sounding = is_enabled and not cancelled`

Everything that decides what Note On/Off to send to the host for a voice
(request flow, `flush_effective_changes`, `flush_suppressed`,
`_current_value`, combination recall, Crescendo, Generals, release on
removal) must compare and send **sounding**, not `is_enabled`. The canceler
has the highest priority: above hand register, General and Crescendo.

### While cancelled

- Hand register toggle still works and its state is kept and saved, exactly
  like a manual voice under an active General: model-only, nothing sent.
- Generals, Crescendo and combination recall still change their
  contributions; nothing is sent for a cancelled voice.
- External host Note On for a cancelled voice (someone pulls it in
  Hauptwerk): update the hand register as today, then send the host an Off so
  it stays silent (unconfirmed, my call). Note Off: just update the model.
- Voice-assignment state feedback to physical devices keeps reflecting the
  **hand register** (`voice.enabled`), as today — the toggle on the device
  must not change because of a canceler.

### Engaging / releasing a canceler

- Compute the sounding state of all voices before and after the change and
  send the differences to the host (see "Host only" below), so: engaging sends Note
  Off for every covered voice currently sounding; releasing sends Note On for
  every covered voice whose `is_enabled` is true and is no longer cancelled
  by anything else.
- **Host only** (my call, settled after review): a voice's protocol key is
  shared by the host and any device whose voice assignment equals the
  protocol channel/note (a confirmer on the same route). Canceler-driven
  sounding changes must reach **only the host**, never those devices (their
  toggle shows the hand register). Send them unconfirmed to the host, like
  `MidiService.release_voice` (`send_unconfirmed` to `"host"`, an expected
  echo, no pending/timeout); do **not** use `flush`, which sends to every
  confirmer on the route. The same host-only unconfirmed path is used for the
  "send Off back" on an external host Note On while cancelled. If this needs a
  host-only send the adapter does not expose yet, add it in
  `EngineAdapter`/`MidiService`; `midi/` already has `send_unconfirmed` with a
  target set.
- Requests on a cancelled voice (hand register, General, Crescendo, recall)
  never call `request_change`/`flush` for that voice; they are model-only.
  When the voice is no longer cancelled, its sounding difference goes to the
  host through the normal request/flush path again.
- **Device press on a cancelled voice** (a confirming device on the protocol
  key presses it): intercept it (`EngineAdapter` press interceptor) so it is
  not forwarded to the host; apply it to the hand register model-only and
  echo the new hand-register state back to that device (unconfirmed, so its
  lamp follows its own press). The host is not told.
- Voice toggles in Registers and Console keep showing the **hand register**
  (as today); "cancelled" appears only through the new read-only checkboxes /
  ReedActive·MixtureActive indicators.

### MIDI control assignment

Four control kinds, added to `midi_control_ids()` / `midi_control_states()` /
`set_midi_control_state()` and to the "assigned" route list in
`engine_adapter.build_routes` exactly like `controller-active` (Crescendo
Active):
- `midi_control_id("canceler", "reed", keyboard_id)`
- `midi_control_id("canceler", "mixture", keyboard_id)`
- `midi_control_id("canceler", "reed", "general")`
- `midi_control_id("canceler", "mixture", "general")`

Confirmers: the assigned devices with a MIDI OUT (normal confirmer rule).
**Never** the host — no "Receive host confirmation" option for these. With
no confirming device the control is model-only. Note On = engage, Note Off =
release, same as other toggle controls. Assignable from wherever Crescendo
Active is assigned (same assignment UI). Keyboard removal prunes its
canceler assignments (existing `_prune_midi_assignments` handles it once the
IDs are in `midi_control_ids`).

## UI

### Voice dialog (`ui/dialogs/voice_dialog.py`)

Name `QLineEdit`, type `QComboBox`, footage `QLineEdit` (placeholder
`e.g. 8 or 2 2/3`, optional). Validation error shown in the dialog; OK
disabled or rejected while footage is invalid. Same dialog for add and edit.

### Registers tab (`ui/panels/voices_panel.py`)

- Above all keyboard sections: general "Reeds off" / "Mixtures off"
  checkboxes.
- In each keyboard section (top): that keyboard's "Reeds off" /
  "Mixtures off" checkboxes.
- Each voice row: two new **read-only** (disabled) checkboxes, "Reed
  cancelled" / "Mixture cancelled", checked when that voice is currently
  cancelled by a reed / mixture canceler (general or keyboard).
- Voice rows show `voice_label` and the sort order above.

### Console tab (`ui/panels/console_panel.py`)

- A row of two general switches ("Reeds off", "Mixtures off") placed between
  the couplers block and the voices block.
- In each keyboard voice group, two canceler switches at the **top** of the
  group (under the group header).
- Each voice toggle's existing `reed` / `mixture` indicators
  (`ConsoleToggle` indicators, currently never lit) are lit when that voice is
  cancelled by a reed / mixture canceler.
- Switches are `ConsoleToggle`s (or same size class) — touch-sized, with
  object names like `console-canceler-general-reed`,
  `console-canceler-reed`, for later QSS. Updates go through the existing
  `_console_refresh` path; structure fingerprint includes canceler presence
  if needed for rebuilds.

## Constraints

- `midi/` stays Qt-free and needs no change unless something generic is
  missing (expected: none).
- Facade + components pattern: new logic lives in a component (e.g.
  `organ_components/cancelers.py`) with thin delegations on `OrganService`.
- TDD: new behaviour covered by tests in `tests/` using existing fakes;
  full suite must stay green (`python -m pytest`).
- Update `README.md` / `CLAUDE.md` where behaviour/protocol notes change.

## Left to the builder

- Exact component/file split, helper names, enum placement.
- Exact derived-change timeout handling for canceler flushes (within the
  anti-goals).
- Layout details beyond the placements stated above.
