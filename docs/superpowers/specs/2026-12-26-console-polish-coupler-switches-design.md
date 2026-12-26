# Console polish and coupler switches (C / O)

Short design, 2026-12-26.

## Intent

A set of small fixes to Registers and Console, plus global and per-keyboard
switches that silence couplers.

Non-goals: no user manual update, no MIDI control of the transposer, no new
layout of the Console.

## Cosmetics

1. **Registers switches.** The R, M, A, F tiles become ordinary switches like
   the others on that panel: "Reeds off", "Mixtures off", "Anches", "Fonds",
   plus the new "Couplers", "Octaves". Behaviour is unchanged ("... off"
   checked = silenced; the others checked = sounding). MIDI assignment from
   their context menu stays. The Console keeps its letter tiles.
2. **Coupler gap in Console.** Within a destination block, the groups unison,
   Super, Sub and B/M are separated by about twice the current tile gap (8 px).
3. **Concert mode** hides the instrument name (in the second Console window
   too, while concert mode is on).
4. **Transposer:** `Transposer  [<] 0 [>] [0]` instead of the spin box. The
   value is read-only and signed (`+1`, `-1`, `0`), range -11..+11; `[0]`
   returns to 0. Panic and a profile change still reset it.
5. **Narrow screens.** The Combinations digit squares (0-9, T0-T9) shrink with
   the available width; the layout stays. This must hold down to about 970 px.
   "Concert mode" stays at the right edge of the window.

## Couplers (C) and Octaves (O)

- **C** covers unison couplers between different keyboards and bass/melody
  couplers. **O** covers super and sub couplers, including a keyboard's own.
- A keyboard's own unison (I/I) is affected by neither.
- Scope: one general pair and one pair per keyboard. A keyboard's pair acts on
  the couplers heard when playing it (its destination block). A coupler sounds
  only if both the general and the keyboard switch allow it.
- Both default to on, are runtime only (not saved; reset when a profile is
  loaded), like Anches/Fonds. Panic leaves them alone.
- Lit / checked = couplers work. Switching off never changes a coupler's own
  state: its toggle keeps showing it, and switching on restores the sound,
  held notes included.
- Console: two more tiles, C and O, after R M A F (general row and every
  keyboard row). The narrowest keyboard column widens slightly to fit six.
- MIDI: assignable like the other four, with the same confirmation rules.

## Approaches

**C / O.** Chosen: extend the mechanism behind Anches/Fonds (a runtime flag
that suppresses, control ids `canceler:[kind, scope]`). It gives MIDI
assignment and keeps coupler states. Rejected: switching couplers off and
restoring them later, which loses state when a General or the Crescendo acts
in between.

**Narrow screens.** Chosen by the owner: shrink the digits. Rejected:
wrapping the Combinations panel into two rows (taller, smaller register
tiles); a horizontal scroll bar (hides part of the Console while playing).

## Constraint for the implementation

`Coupler.is_enabled` is read both for sounding (host, internal routing) and
for capturing state (combinations, Generals, recording, Crescendo snapshots).
Suppression must reach the first and not the second: saving a combination
while C is off must still store the couplers as on. MIDI lamps for couplers
show the coupler's own state, as voice toggles do in the app.

## Left to the builder

Names of the new flags and kinds, how the gap behaves when a coupler block
wraps, and the digit sizing formula.
