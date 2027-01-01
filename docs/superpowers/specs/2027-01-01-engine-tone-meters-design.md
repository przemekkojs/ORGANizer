# Pedal volume, auto width, treble control, spectrum and meters

2027-01-01. "(owner)" marks what the owner asked for or decided, "(call)" a
choice made while writing; any call may be overturned.

## Intent

The high notes of the synth are much too quiet and the treble cut is audible as
a hard step (owner). The owner wants to control it smoothly and to see what it
does, to set the pedal's loudness, and to get a coherent spatial sound with one
button.

Built in three steps, each usable on its own (call): 1) pedal volume and auto
width, 2) balance and treble filter, 3) spectrum and meters.

## Approaches to the treble control

| | Approach | Trade-off |
|---|---|---|
| A | Sliders change the rules baked into pipe tables | No Rust change; heard only after release, held notes restart |
| B | Everything live in the engine | Smoothest; the engine would need each pipe's pitch |
| **C** | **Live treble filter in the engine, high-note loudness in the tables** | Smooth where tuning needs it (owner's choice) |

## 1. Pedal volume and auto width

**Pedal volume:** a slider on the Engine tab, -12..+12 dB, default 0, on top of
today's fixed pedal boost, heard while dragging (call). It acts on the pedal
keyboard in every mode and is saved with the sound settings, like the master
volume (call).

**Auto width:** a button on Registers that sets the width slider of every
voice, overwriting the current values (call). The result is coherent and
spatial: low stops near the centre, high stops far out, strings wider than
flutes (owner).

    width = footage term + family term

- footage term: 0 at 8', +20 per octave up, -20 per octave down (16' -20,
  4' +20, 2' +40, 1' +60) (call);
- family term: flute -10, principal 0, string +10 (owner); reeds 0, mixtures
  +10 (call);
- voices of one keyboard that would get the same value are moved apart in
  steps of 4 around it (call);
- the value is kept within -100..100.

## 2. Balance and treble filter

Today `sound/synth/balance.py` softens pipes above c' by 4.5 dB per octave and
harmonics above 2 kHz by a further 2.25 dB per octave, both with a sharp corner,
both baked into the pipe tables.

**High notes** (slider "High notes"): the slope above c', 0..6 dB per octave,
default 2.0 (today 4.5), with the corner spread over about an octave (call).
Applied when the slider is released; held notes restart.

**Treble filter** (sliders "Frequency" and "Strength"): replaces the baked cut
above 2 kHz. A gentle high shelf in the engine with no hard corner: frequency
1..10 kHz (default 3 kHz), strength 0..18 dB of cut (default 6) (call). Heard
while dragging, on held notes too; strength 0 is off.

Both are saved with the sound settings (call). The filter acts in synth mode
only, so recorded sample sets are never cut (call); synthesized voices inside
Sampler mode are therefore unfiltered.

Stops fitted with "Fit" keep their corrections and will sound brighter than
before by the amount the new rules differ from the old.

## 3. Spectrum and meters

**Spectrum:** on the Engine tab, live, logarithmic 30 Hz..16 kHz, level in dB,
with the filter's curve drawn over it (owner). The line shows the dry signal,
without reverb (owner). A checkbox "Wet" adds a second line, the reverb alone
(owner asked for the flag and the two lines; "reverb alone" is a call).

**Meters and volume:** separate L and R peak meters with a dB scale beside a
finer master volume slider (0.5 dB steps, value shown) (owner: more exact, per
side; the steps are a call). The meter in the menu bar stays as it is (owner).

The analysis runs in the sound process; the app process stays free of numpy.
It runs only while the Engine tab is visible, about 20 updates a second, and
must never delay the audio callback (call). This needs an engine change (a tap
for dry and wet, left and right peaks), so the engine API version goes up.

## Checking it

Auto width and the balance rules by unit tests; the filter and the taps by
engine tests; the look and the sound by the owner. The default values above are
starting points to be tuned by ear.
