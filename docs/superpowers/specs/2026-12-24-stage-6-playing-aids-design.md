# Stage 6: playing aids — design

Status: approved by the owner on 2026-12-25, with the changes below.

## Why

Missing everyday console functions compared with Hauptwerk and GrandOrgue.

## Design

- **Reversible pistons:** already covered by project 0 (momentary types toggle). No work here.
- **Divisionals:** 8 per keyboard, stored inside the general combination number (as on real organs:
  "Set" + piston). They change only that keyboard's voices and tremolo.
- **Bass and melody couplers:** every ordered pair of different keyboards has a bass (B) and a
  melody (M) coupler, labelled like other couplers (`II/I B`: the lowest key held on I also plays
  II). Shown with the other couplers on Registers and on the Console, in two colours of their own.
  They are played by the app; their protocol notes are on logical channel **13**, note =
  played slot * 12 + sounding slot * 2 + (0 bass, 1 melody), 0..71 (channel 12 has too few free
  notes). Combinations, Generals and Crescendo treat them like other couplers.
- **Transposer:** -11..+11 semitones for all keyboards, not saved, shown on the Console; applies to
  host and built-in engine.
- **MIDI recorder:** records keyboard notes (as sent to the virtual output) and register changes
  (the registration at the start, then every effective change, as protocol notes) into `.mid`,
  with or without a host; playback plays the notes to the same output and applies the registers.
  Buttons on the Console.
- **Audio recording:** the built-in engine streams its output to a 24-bit WAV file while playing
  (bounded queue, nothing kept in RAM).
- **LCD panels:** Hauptwerk-compatible text panels showing combination number and Crescendo stage.
  The message format is **not in the user guide and must be confirmed on real hardware** before
  implementing; the task is last and optional.

## Approaches

- Divisionals: **inside combination slots (chosen)**; a separate bank number per keyboard is more
  flexible but adds controls to every manual.
- Audio: **tap in the engine process (chosen)**; recording a loopback device needs user setup.

## Owner decisions

No LCD panels: Task 6 is dropped.
