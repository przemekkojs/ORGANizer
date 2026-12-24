# Stage 6: playing aids — design

Status: proposed, not yet reviewed by the owner.

## Why

Missing everyday console functions compared with Hauptwerk and GrandOrgue.

## Design

- **Reversible pistons:** already covered by project 0 (momentary types toggle). No work here.
- **Divisionals:** 8 per keyboard, stored inside the general combination number (as on real organs:
  "Set" + piston). They change only that keyboard's voices and tremolo.
- **Bass and melody couplers:** couple only the lowest / highest held key of the source keyboard.
  They use the two free notes per destination block on channel 12 (one source per destination each).
- **Transposer:** -11..+11 semitones for all keyboards, not saved, shown on the Console; applies to
  host and built-in engine.
- **MIDI recorder:** records the notes and register changes sent to the virtual output into `.mid`;
  playback feeds them back through the same paths.
- **Audio recording:** the built-in engine writes its output to a WAV file.
- **LCD panels:** Hauptwerk-compatible text panels showing combination number and Crescendo stage.
  The message format is **not in the user guide and must be confirmed on real hardware** before
  implementing; the task is last and optional.

## Approaches

- Divisionals: **inside combination slots (chosen)**; a separate bank number per keyboard is more
  flexible but adds controls to every manual.
- Audio: **tap in the engine process (chosen)**; recording a loopback device needs user setup.

## Owner decisions

Do you have (or plan) LCD panels? Without one, Task 6 is skipped.

## Estimated time

4–6 h with tests (LCD +0.5 h).
