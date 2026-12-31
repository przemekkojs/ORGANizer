# Softer treble, fuller pedal, and a volume slider per division

2026-12-29.

"(owner)" marks what the owner asked for or decided. "(call)" marks a choice
made while writing this document; any of them may be overturned.

## Intent

In the synthesizer the organ sounds far too bright: every pipe above 4' is tiring
(owner). The bass should stay as full or get fuller, and the pedal must not
disappear under the manuals (owner). The owner listens on ADAM Audio studio
monitors fed from a mixer, and also wants to set the loudness of each division
by ear instead of living with a fixed balance.

The cause: every synth pipe is normalised to the same energy whatever its pitch
(`sound/synth/pipe.py` `_shape`), and the ear is far more sensitive to high
notes. A 1' stop on the key C3 computes about 13 dB louder (A-weighted) than an
8' stop on the same key.

## Goals

- High stops and mixtures no longer tire the ear.
- The pedal is clearly heard under the manuals.
- Every division's volume can be set from -10 to +10 dB (owner), the Floating
  Division included (owner).

## Non-goals and anti-goals

- The balance of recorded sample sets is not changed (owner: the complaint is
  about the synthesizer).
- The sliders are never on the Console (owner).
- No global treble/bass tone control.
- The user manual is not updated (only on request).

## Approaches

1. **Voicing rules in the synthesizer (chosen).** Pipe level and lowest-pipe
   harmonics depend on pitch. Changes the balance between stops, which is where
   the problem is.
2. Shelf filters on the output buses. Cheaper, but a 2' played low lies near
   500 Hz and would hardly change, while 8' reeds would be cut.
3. Approach 1 plus "Treble" and "Pedal" sliders on the Engine tab. Replaced by
   the per-division sliders the owner asked for.

## Part 1: synthesizer voicing

Strength chosen by ear from rendered files (`renders/brzmienie/`): the "medium"
treble, and a pedal between +2 and +4 dB (owner). +3 dB is the middle (call).

All values apply per pipe, a mixture rank by its own frequency `f0`:

- **Level above c'** (261.63 Hz): `-4.5 * log2(f0 / 261.63)` dB. Chiff and wind
  noise follow it.
- **High harmonics:** a harmonic at `fn > 2000 Hz` gets a further
  `-2.25 * log2(fn / 2000)` dB.
- **Lowest pipes:** with `w = clamp(log2(130 / f0), 0, 1)`, harmonics 2..6 are
  first raised to at least -12, -16, -20, -24, -28 dB of the fundamental
  (floor times `w`, linear), then all of them get `+3 * w` dB. This is added
  after the pipe's level is normalised. The floor is what gives the almost pure
  16' flute something to be heard by.
- **Pedal:** synthesized voices on a pedal keyboard play 3 dB louder, on top of
  the existing placement boost. Sampled voices do not.

The treble rules and the lowest-pipe harmonics are exactly what was auditioned;
the pedal was heard at +2 and +4 dB.

Known effects, accepted by ear or stated here: the top octaves of 8' stops are
softer too; mixtures are quieter; lowest manual pipes (for example a Bourdon 16')
get the fuller harmonics as well.

A voice fitted to a recording keeps sounding like the recording, because the fit
measures against the new rules; its correction and volume limits (+-24 dB,
-24..+6 dB) may be reached sooner (call). Existing fits are not recomputed (call).

## Part 2: division volume

- A slider on each keyboard card in the Keyboards tab, -10..+10 dB in 1 dB
  steps, default 0 (owner: range and place). The value is shown beside it.
- A "Floating Division" card on the same tab holding only its slider (call).
- 0 dB is the balance of part 1, so a new or old profile sounds right untouched
  (call).
- Saved per profile with the keyboard (the Floating Division's in the organ
  state), written only when not 0 (call).
- It is heard at once, on held notes, in Synth and Sampler mode (call: a slider
  left at 0 changes nothing in either).
- It follows the division's stops: stops heard through a coupler obey the slider
  of the division they belong to (call).
- Floating stops obey the Floating Division's slider wherever they are coupled.
  Accessories obey it too, except Orage, which obeys the pedal's: they sound from
  those places (call).
- Not part of Generals, combinations or the Crescendo, not MIDI-assignable, and
  not touched by Cancel, Reset or Panic (call).
- It works on the keyboard's output bus, beside the placement gain. The bus gain
  limit (today x4, +12 dB) must leave room for placement plus +10 dB.
- Loud settings can reach the master limiter; that is accepted (call).

## Order of work

1. Part 1, independent of everything else.
2. Part 2 after the Floating Division branch is merged: both change the engine
   protocol, the organ model and the profile version (call).

## Checking

- Tests for the level rule, the lowest-pipe harmonics, the pedal boost (synth
  only), saving and loading of the slider, and its path to the bus.
- The final judgement is the owner's ear, on rendered files and in the program.

## Left to the builder

Where the constants and the code live, the engine message, the widget, and the
profile version number.
