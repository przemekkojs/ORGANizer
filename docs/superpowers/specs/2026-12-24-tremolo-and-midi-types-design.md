# Tremolo parameters and MIDI message types - design

"Project 0": a small project done before the sampler and feature-parity work.

## Intent

1. The player sets how fast and how deep each keyboard's Tremolo is.
2. Other people's consoles differ (converted Johannus organs and the like). The
   owner built a console to suit the application; other users cannot. Every
   switch assignment gets a selectable MIDI message type, as in Hauptwerk, with
   matching MIDI OUT behaviour.

## Goals

- Rate and depth sliders for every keyboard's Tremolo, heard while dragging.
- A message type on every switch assignment, covering notes, control changes,
  NRPN, program changes and constant SysEx.
- Existing profiles and consoles behave exactly as before: the default type is
  today's behaviour.

## Non-goals

- Types for continuous controls (swells, General Swells, Crescendo pedal value).
- Types for keyboard notes, and MIDI channel separation of manuals (next project).
- Manufacturer bitfield and sequence formats (Rodgers, Content, Ahlborn, Makin
  sequences, Phoenix, after-touch bitfields, X-Keys).
- Any change to what the host (Hauptwerk / GrandOrgue) sends or receives on the
  virtual ports (see "Host link").
- Changing the host's own tremulants: the sliders affect the built-in engine only.
- The user manual (updated only when the owner asks).

## Anti-goals

- A console that works today must not need reassigning.
- A toggle-type device's own press must never be answered with a message that
  flips it back when the press took effect.

## Approaches

Scope of types (the owner chose the second, plus constant SysEx):

| Approach | Trade-off |
|---|---|
| Note types only | smallest; consoles sending PC, CC, NRPN or SysEx still do not work |
| **Note, CC, NRPN, program change, plus constant SysEx** (chosen) | covers Johannus stops (toggling PC) and pistons (SysEx, learnt byte for byte) without knowing any vendor format |
| All vendor formats | cannot be tested without the hardware |

Where the types live (the builder's side, decided here):

| Approach | Trade-off |
|---|---|
| **New types are decoded in the app's assignment layer and get unconfirmed state feedback** (chosen) | the confirming engine is untouched; new types have no confirm/rollback |
| Teach `ConfirmationTracker` every type | confirmation for CC/NRPN devices too, at the cost of the most delicate code in the project |

## Part 1: Tremolo parameters

### Behaviour

- In Registers, the Tremolo box of a keyboard gets a context-menu item
  "Parameters..." next to "Assign MIDI...", shown when the engine mode is
  `synth` or `sampler` (as for voices). There is no such dialog today.
- The dialog has two sliders with a value label, and a "Reset" button:
  - **Rate**: 0.5 to 15.0 Hz in steps of 0.1. Default 5.6.
  - **Depth**: 1 to 100 cents, the peak deviation in each direction (100 =
    a semitone up and a semitone down). Default 10.
- Changes apply and are saved (deferred save) as the slider moves, like the
  voice parameters dialog.
- Reset removes both stored values, so the defaults apply again.
- Depth also scales the amplitude and tone parts of the tremolo (builder-visible
  call, not asked of the owner): factor = `min(depth / 10, 2)` applied to the
  default `amp_depth` 0.18 and `tone_depth` 0.15. So 1 cent is nearly inaudible,
  10 cents sounds as today, 20 cents and more doubles the other two parts.

### Data

- `Tremolo.depth_cents: float | None` beside the existing `rate_hz`; saved as
  `"depth_cents"` only when set. `ProfileStore.VERSION` takes the next free number (9 once `feat/synth-fit`, which uses 8, is merged).
- A rate imported from a sample set shows as the slider's value.
- `KeyboardModulation` gains `tremolo_depth_cents`; `NativeMixer.set_modulation`
  sets the existing bus params (rate, pitch, amp, tone). The Rust engine already
  accepts 0..100 cents and 0.5..15 Hz, so no Rust change is expected.

## Part 2: MIDI message types

### Which controls

Every control that is assignable today and is switched or pressed: voices,
couplers, Tremolo, Generals, cancelers, Fonds/Anches, swell and Crescendo
activation, combination buttons. Not the continuous values.

### Types

One dropdown, "Message type", in the assignment dialog:

| Type | Turns on | Turns off | Sent to MIDI OUT ("same as input") |
|---|---|---|---|
| Note on/off (default) | Note On | Note Off | as today, including confirmation |
| CC on/off | CC value 127 | value 0 | 127 / 0 |
| NRPN on/off | NRPN value 127 | value 0 | 127 / 0 |
| Momentary: note | each Note On (velocity > 0) toggles | - | Note On / Note Off by state |
| Momentary: CC | each value 127 toggles | - | 127 / 0 by state |
| Momentary: NRPN | each value 127 toggles | - | 127 / 0 by state |
| Momentary: program change | each message toggles | - | nothing |
| Momentary: constant SysEx | each exact match toggles | - | nothing |
| Alternating note on/off | every Note On and Note Off toggles | - | Note On / Note Off by state |
| Alternating CC 127/0 | every 127 and every 0 toggles | - | 127 / 0 by state |
| Toggling program change (Johannus, Makin, Wyvern) | each message toggles | - | the same program change, only when the tab's assumed position differs from the control's effective state |

- Other CC/NRPN values are ignored.
- For action buttons (combination buttons), "turns on" and "toggles" both mean
  one press; "off" messages are ignored.
- Momentary and toggling types ignore an identical message repeated within
  100 ms (contact bounce).

### Toggling tabs

A toggling program change carries no state, so the application keeps an assumed
position for each such tab:

- every tab is assumed **off** when a profile is loaded (rescans and endpoint
  reconnects keep the assumption);
- each press flips the assumption;
- whenever the control's effective state differs from the assumption, one
  program change is sent and the assumption flips. This covers Generals,
  combinations, Crescendo, cancelers, the startup state (unison couplers on by
  default) and Panic.

So under an active General or a canceler a tab follows the effective state, as
lamps do today. If the console's tabs were not all off at start, those tabs are
inverted; the player moves them by hand with the control off and reloads the
profile. This is a limit of the format.

### Host link

- Voices and couplers reach the host on their protocol keys, whatever the type
  of their assignment.
- Tremolo (always) and Generals, activations and buttons (with "Receive host
  confirmation") use the assignment's note toward the host today. A non-default
  assignment keeps an optional **host channel and note** (`channel`, `note` in
  the file). Changing the type of a note assignment keeps them, so the host
  behaves as before; the dialog shows them as "Host note".
- A message from the host on that note is always read as on/off, never as a
  toggle, whatever the type.
- "Receive host confirmation" stays unavailable for non-default types: the host
  is sent the change but not awaited.

### MIDI OUT override

Per assignment: **Output**: "Same as input" (default), "Note on/off", "NRPN
on/off" or "None". Note and NRPN take their own channel and number. This is what
gives a SysEx or program change piston a lamp.

### Confirmation

Only the default type with "Same as input" output takes part in the confirming
engine (confirm, rollback, "Receive host confirmation"), exactly as today. Every
other type or output is applied like a user action and the device gets
unconfirmed state feedback.

- Today that feedback exists only for voices, couplers and Tremolo
  (`send_state_feedback`). Generals, cancelers, Fonds/Anches, activations and the
  Set button need a state-change notification once they have no engine route.
- An echo of feedback is absorbed for `PULSE_ECHO_TIMEOUT` (0.25 s), not the 1 s
  used today, so that a console which does not echo loses no real press. The
  expected-echo memory, today keyed on note on/off, must cover the new messages.

### Detect

The existing scan button listens for note, CC (127 or 0), NRPN (the CC 99/98/6
sequence), program change and SysEx. It fills message kind, channel and number
(or the SysEx bytes) and picks the default type of that kind: note on/off, CC
on/off, NRPN on/off, momentary program change, momentary SysEx. The user changes
the behaviour in the dropdown. An existing assignment's behaviour is kept when
the newly detected kind matches it.

### Data

`MidiControlAssignment` keeps `channel`, `note`, `device_ids`, `host_confirms`
(for non-default types `channel`/`note` are the optional host note) and gains
`type` (omitted when default), the input's own `input_channel` and `number`
(NRPN up to 16383), or `sysex` (hex string), and `output` (omitted when "same as
input").
Default assignments are saved byte for byte as today. Same profile version 8.

### Collisions and pass-through

- A CC switch may not use the CC number of a swell or Crescendo on the same
  device, on any channel (the engine matches swells on the device's logical
  channel). An NRPN switch is refused on a device whose swell or Crescendo uses
  CC 99, 98, 6 or 38.
- A matched message of a new type is not forwarded to the virtual output port.
  Forwarding happens on the driver's input thread, so this needs a filter hook in
  `midi/`. Note assignments keep their current pass-through.
- Assignments for "any device" keep today's rule: no feedback.

## Testing

Fakes only (`tests/fakes.py`): one decode and one feedback test per table row,
detection per kind, default-type regression (existing tests unchanged), profile
round trip and old-profile load, tremolo dialog and modulation message. No
Johannus or other vendor console is available, so those types are verified
against synthetic messages only.

## Left to the builder

Module layout (the decoder belongs in `midi/`, Qt-free), dialog layout, the
internal names, and the scan's collection window for NRPN.
