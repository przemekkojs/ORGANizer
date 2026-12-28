# Fixed pistons, General Coupler, Sostenuto, Random Voices and Console colours

2026-12-28.

## Intent

`docs/competitors.md` lists Tutti-style pistons as a cheap, visible gap and names
sostenuto as missing. This adds playing aids that are always there, without
setting anything up, and makes the Console's switches one colour.

## Goals

- Fixed pistons MP, MF, F, FF, TT and RT that need no programming.
- A General Coupler that couples the whole instrument with one switch.
- A Sostenuto switch per keyboard.
- A Random Voices piston (RV).
- One accent colour for the small Console switches and the menu-bar buttons; one
  letter on each of the four combination buttons.

## Non-goals and anti-goals

- No editing of the fixed pistons' contents.
- No new lamps on register switches for pistons or the General Coupler.
- Neither pistons nor the General Coupler appear in Crescendo stages or in the
  Generals matrix, and combinations never store them as switches.
- Anti-goal: a piston or the General Coupler that changes the hand registration
  or the stored state of a coupler.
- The user manual is not updated (only on request).

## Approaches

### Fixed pistons

1. **A built-in General (chosen).** The piston's states are computed and go into
   the slot the active General uses (`general_enabled`). Exclusivity with
   Generals, HR, cancellers, Panic, confirmation and the host come with it; no
   lamp, because a piston is not in `state.generals`.
2. A fourth layer in the model. Would let a piston and a General sound together,
   which is not wanted; every place that derives a register state would change.
3. A layer only at the output. Rejected: host, meters and device feedback would
   disagree with the model.

### General Coupler

It adds to whatever is registered rather than replacing it, so it is not a
General. It changes only what **sounds** (`Coupler.sounds`), as the C/O switches
do in the opposite direction; `Coupler.is_enabled` is untouched.

### Sostenuto

Held in the MIDI layer before couplers, so the host, couplers and the built-in
engine all hear it. Holding in the sound engine was rejected: the host would not
hear it.

## Design

### Fixed pistons

| Label | Stops | Couplers |
|---|---|---|
| MP | manuals: 8'; pedal: 16' and 8'; no reeds, no mixtures | pyramid |
| MF | not marked Anches, no mixtures | pyramid |
| F | everything but mixtures | pyramid |
| FF | everything | pyramid |
| TT | everything | pyramid and every octave coupler |
| RT | reed voices only | pyramid |

- "Reed" and "mixture" are the voice types; "Anches" is the voice's Anches flag
  (MF leaves out the whole Anches section; a reed kept in Fonds is included).
- "8'" and "16'" compare the footage value; a voice without footage is not in MP.
- Every piston also keeps each keyboard's own unison (I/I, II/II, P/P) on.
  Bass and melody couplers are off.
- Only voices carried by a keyboard are included; a voice is in the piston if it
  qualifies on any keyboard carrying it. Voices beyond the edition's limit stay
  out, as everywhere.
- Tremolos are **not** touched: under a piston the hand tremolo keeps sounding.
- R/M/A/F/C/O keep silencing their groups.
- States are computed from the current instrument whenever the piston is applied
  (press, and again after voices, keyboards or footage change).
- Latching: a press engages it and it stays lit; a second press or HR releases
  it. At most one of the six pistons and the Generals is active. While active,
  hand toggles are stored but not heard; Crescendo still adds on top.
- A combination recall (digit, T digit, +, -, Trigger, Reset, Cancel,
  divisionals) **releases an active piston**, so the recalled registration is heard. An active
  General behaves as it does today.
- Set while a piston is active stores the voices and couplers the piston gives,
  as with a General; what only the General Coupler adds is not stored.
- Runtime only: nothing about an active piston is saved.

### Keyboard hierarchy

- Keyboards panel: each manual card gets a selector I, II, III, ... with as many
  entries as there are manuals. Numbers are unique: choosing a taken one swaps
  the two. The pedal has no selector and is below every manual.
- Stored per keyboard (optional field, profile `VERSION` 14). A profile without
  it, a new manual, a template and an import use creation order; removing a
  manual closes the gap.

### General Coupler

- The pyramid: every higher manual to every lower one and to the pedal, unison
  only. In the program's labels (source/destination, destination is played), for
  two manuals: II/I, II/P, I/P. The own unisons are already on by default and the
  General Coupler does not force them.
- A toggle, labelled "GC", at the top of the Console Couplers section.
- While on, the pyramid couplers sound whatever their own state, a General or a
  piston says. Their switches and lamps do not change, nothing stores them, and
  turning one of them off by hand is heard only after GC is off. The host must
  not receive Off for a coupler GC keeps sounding; differences go to the host
  unconfirmed, as canceller changes do.
- The C switch (general or of the played keyboard) silences it too.
- Held notes follow it at once.
- Panic, combination Reset and Cancel turn it off; a recall does not. Runtime
  only.

### Random Voices (RV)

- A button in the "Voice cancellers" row of the Console, at its right end, apart
  from R/M/A/F/C/O, labelled "RV", tooltip "Random voices".
- Each voice carried by a keyboard is drawn with probability 1/2. No minimum per
  keyboard.
- It writes the **hand registration**: it releases an active General or piston,
  turns GC off, turns every coupler off except the own unisons, and leaves
  tremolos alone.
- It goes the same way as a combination recall (so confirmation, cancellers and
  Crescendo behave the same). Recalling the combination restores it.

### Sostenuto

- A tile "S" per keyboard, right of that keyboard's R/M/A/F/C/O tiles and set
  apart from them; both Console windows. `GROUP_MIN_WIDTH` and the fit
  calculation must allow for the seventh tile.
- While on, no key release on that keyboard takes effect. A **group** runs from
  the first key pressed until no key of that keyboard is physically down. The
  group keeps sounding until the first key press of the next group, which
  releases it and starts anew. Holding one key and playing thirty others keeps
  all thirty-one. There is no time window.
- Turned on with keys down: they belong to the group. Turned off: notes not
  physically held stop.
- Couplers, transposer, stop changes and zones apply to held notes as to pressed
  ones. It applies to the keyboard a split input plays, not to the device.
- Turned off by Panic, a profile change, a change of keyboard assignment or
  inputs, a MIDI rescan and a device (re)connection.
- Runtime only.

### MIDI assignment

- Pistons, GC, RV and each Sostenuto are assignable, with the same message types
  as other switches. Pistons, GC and Sostenuto are toggles with lamp feedback; RV
  is a one-shot button like the Combinations ones. None has a protocol note: the
  host hears only the resulting voices, couplers and keys.
- The assignment list is a new "Pistons" card on the Generals tab, with the same
  context menu as the other assignable controls.
- Releasing a piston because another piston or General took over sends its Off to
  its devices, as for Generals.

### Console layout and colours

- Generals section: HR, MP, MF, F, FF, TT, RT, then the user's Generals. The
  fixed pistons look like the other General buttons.
- Combinations: the row under the number is **S X R T** (Set, Cancel, Reset,
  Trigger) as square accent buttons with one letter and a tooltip with the full
  word. Set is lit while armed.
- The `accent` theme role (as HR) replaces: the green of checked R/M/A/F/C/O and
  the new S tiles, checked square controller switches on the Console, Rescan MIDI,
  and both Panic buttons (red today; they lose the warning colour, by choice).
  Note that `accent` is blue only in Midnight; Graphite and Light stay their own
  accent. Voice, coupler and tremolo tiles keep their colours.
- Pistons, GC, RV and Sostenuto are Console-only (not on the Registers tab).

## Left to the builder

- Module boundaries, control ids, where the piston tables live (a Qt-free module
  beside the model is the natural place).
- Exact spacing of the new tiles.
- MIDI recordings: takes already hold the keys as sent, so nothing extra is
  required for Sostenuto or GC; check that playback does not apply them twice.

## Stages

1. Colours and combination buttons.
2. Keyboard hierarchy, General Coupler, fixed pistons, RV, their MIDI
   assignment.
3. Sostenuto.
