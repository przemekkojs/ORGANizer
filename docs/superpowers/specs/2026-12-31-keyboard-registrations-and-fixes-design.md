# Keyboard registrations, floating couplers, pedal range, combination X

2026-12-31. "(owner)" marks what the owner asked for or decided, "(call)" a
choice made while writing; any call may be overturned.

## Intent

Five things the owner met while playing: the combinations X behaves as if at
random; the eight divisionals per keyboard are not what the owner wants in their
place; the Floating Division follows couplers it should not; and a swell pedal
that sends about 20..100 never opens or closes fully.

## 1. Combinations X

Today it selects 0000, clears, then recalls what is stored in 0000, which looks
random. New (owner): select 0000 and clear every register; nothing is recalled.
It also releases an active General, so nothing stays lit (call). Crescendo stays
where its pedal is (call).

## 2. Keyboard registrations 1-5 (replace the divisionals)

- Registers: each voice has five checkboxes 1..5 (owner). Off in old profiles
  (owner). Saved per profile and keyboard; voices only, no couplers, tremolo,
  floating stops or accessories (call).
- Console, each keyboard: `0 1 2 3 4 5 X` (see "Open").
  1..5 grey, 0 and X in the accent colour (owner).
- 1..5 work like fixed Generals for that keyboard (owner): while one is active
  its ticked voices sound. The hand registers can still be changed underneath
  (owner) and are heard again after 0.
- 0: back to the hand registers (owner). Lit while no 1..5 is active (call).
- X: back to the hand registers and switch that keyboard's hand voices off
  (owner).
- The active number pressed again releases it, as a General does (call).
- Crescendo adds its voices, as over a General (call). Between a General or a
  fixed piston and 1..5 the last pressed wins; 1..5 changes only its own
  keyboard (call).
- Combinations X, Reset and Panic return every keyboard to the hand; recalls and
  saves deal with the hand registers only (call).
- The active number is not saved (call). 0..5 and X are MIDI-assignable (call).
- The divisionals, their Set-to-store behaviour and their buttons go (owner).
  Stored divisionals and their MIDI assignments stay in the files, unused, per
  the project rule never to delete stored data.

## 3. Floating Division couplers

- A floating coupler hears only keys pressed on its own keyboard, after the
  transposer and not through other couplers, so III/I no longer carries III's
  floating stops to I (owner: couplers are not transitive).
- New coupler "All keyboards" joins every keyboard (owner). It is stored,
  recalled and MIDI-assigned like the other floating couplers (call).
- Accessories are unchanged (call).

## 4. CC range of Swells, General Swells and Crescendo

- "CC min" left and "CC max" right of the slider (owner), default 0 and 127.
- The pedal's range is scaled to 0..127 and clamped; Invert applies as before
  (call). The program, the sound engine and the host get the scaled value; a
  confirming device still sees its own raw value echoed (call).
- Automatic scan, as in Hauptwerk (owner): the dialog asks to move the pedal a
  few times from minimum to maximum, shows the range seen, and fills CC, min and
  max on confirm. A range narrower than 20 is refused (call).

## Approaches

Registrations: (a) override one keyboard the way a General overrides, leaving
the hand state untouched - chosen, the only one that lets the hand change
underneath; (b) write the hand registers and restore them on 0 - loses those
changes.

CC range: (a) scale where the value comes in - chosen, everything after it
already expects 0..127; (b) scale at each consumer - several places to keep in
step.

## Other

- All editions (call). Profile version 16, everything new written only when not
  default (call). The user manual is not updated.
- Work is on `feature/console-fixes`, on top of `feature/synth-balance`.
- Tests for each rule above; the pedal itself and the look of the buttons are
  checked by the owner.

## Left to the builder

Names, data layout, widgets and messages.

## Open

The owner wrote that X is "to the left of 5", and earlier "after 5". Assumed:
`0 1 2 3 4 5 X`.
