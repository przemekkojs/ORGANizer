# Stage 4: sample realism — design

Status: proposed, not yet reviewed by the owner.

## Why

The importer drops tremmed ranks, keeps one loop and one attack. The tremolo is a generic LFO, and
long notes repeat audibly. Noises (blower, stop and key action) have no triggers.

## Design

**Recorded tremulant.** A tremmed rank matching a normal rank (same stop, same notes) is imported as
`tremmed: {attack, release}` on the layer. With the keyboard's Tremolo on, such a voice plays the
recordings and ignores the LFO; other voices keep the LFO. Toggling restarts the held notes of the
voices that have recordings. The rate and depth sliders do not affect recordings.

**Loops and attacks.** Layers gain `loops: [[start, end], ...]` (up to 8) and
`attacks: [{attack, max_ms_since_release}]` for repeated notes. The engine picks the next loop at
random at each loop end. Velocity-dependent attacks are not imported.

**Import option.** The import preview gets "Import multiple attacks" beside stage 3's
"Import multiple releases" (owner, 2026-12-24). Off imports one attack per layer, as today.

**Noises.** A voice gets an optional **noise role**, set by the user in the Registers menu:
`blower` (loops while the engine plays and the voice is drawn), `stop` (one shot when any register
changes), `key` (one shot with each key press and release on its keyboard). Noise stops are already
importable as ordinary voices.

`.voice` stays version 1 (additive keys). Existing imports must be imported again.

## Approaches

- Noises: **roles chosen by the user (chosen)**; automatic mapping from the definition's switches is
  much larger and differs per set.
- Tremolo: **separate recordings (chosen)**; deriving an LFO from the recordings would be cheaper in
  RAM but lose the timbre change.

## Estimated time

4–6 h with tests, without listening checks. It can be delivered as three parts (4a tremulant,
4b loops and attacks, 4c noises).
