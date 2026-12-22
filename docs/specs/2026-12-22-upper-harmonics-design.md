# Harmonics above the 32nd for reeds

## Intent

Reeds sound artificial in the low registers. The synth stops at harmonic 32, which at 65 Hz (an 8' C2) is
2.1 kHz, so everything above is missing. Stage 2 (a) of `2026-12-21-voice-fit-perceptual-design.md`.

## Offline check (2026-12-22, the 24 recorded reed notes below MIDI 60)

Harmonics 33..128 were added in numpy to the current renders, with the amplitudes of the voicing's formula
lowered by a fixed number of dB.

| render | primary | secondary | level above h32, median |
|---|---|---|---|
| now | 3.57 | 3.10 | -73.9 dB |
| lowered 12 dB | 2.65 | 2.66 | -37 dB |
| lowered 18 dB | 2.54 | 2.62 | -43 dB |
| recording | - | - | -39.7 dB |

Adding the recordings' own harmonics above h32 gives 2.35 / 2.24, so the formula comes close. The level was
chosen on the same notes it was scored on (no hold-out). Harmonics 9..32 are also 6 dB weaker than in the
recordings; the refit below is expected to address that.

## Approaches

1. **Harmonics in the existing fourth band table (chosen).** A table of 2048 samples holds far more than 32
   harmonics, so the band becomes 11..128. No Rust change, no extra memory or render time; only building a
   pipe's tables costs more.
2. A fifth band in Rust, with its own attack and brightness: more control, but `API_VERSION`, more memory and
   CPU, and nothing measured says the upper harmonics need their own envelope.

## Design

- `SpectrumParams.upper_db: float | None = None`. `None`: the pipe has 32 harmonics and its tables are byte for
  byte as today. A value: harmonics 33..128 are added to band 4 at the formula's amplitude times that many dB.
  Harmonics above the Nyquist headroom are dropped as today, so high notes get none.
- Jitter and phases of the new harmonics come from their own random stream, so harmonics 1..32 of a pipe do not
  change.
- Only `reed` gets a value. Brightness, attack, nasal and quint treat the new harmonics as part of band 4 (quint
  is unaffected).
- `tools/voice_fit` searches `upper_db` (-36..0) for types that have it. Reed is refitted; the result is applied
  only if it wins on both metrics on held-out notes, and after the user's approval.
- No user parameter.

## Testing

- `upper_db=None`: tables identical to today's for every type.
- With a value: harmonics 1..32 keep their ratios and phases, harmonics above 32 appear, the pipe's loudness
  is unchanged, nothing reaches the Nyquist headroom.
- The table-build time of a reed voice stays acceptable: the existing engine perf test still passes and the
  build time of notes 36..96 is reported.
