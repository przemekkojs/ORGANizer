# Spatial placement: pipe panorama, keyboard position, pedal boost

## Intent

Selected voices sound good, but tutti quickly becomes tiring. The likely cause: the whole instrument
sounds from one point, everything in the centre and at one distance. Separately, the pedal is barely
audible. The instrument should get width (C and C# sides), depth and height (keyboard placement), and a
stronger pedal. This comes before the postponed PyInstaller packaging.

## Goals

- Every voice spreads its pipes over C (left) and C# (right) sides, the largest pipes outermost.
- A "width" slider per voice in Registers, -100..100.
- Left-right, height and depth placement per keyboard; farther keyboards also sound slightly later.
- Keyboards of type Pedal are louder, overall and in the bass, independently of their placement.
- Both the synth and the sampler mode.

## Non-goals

- Per-pipe binaural simulation (interaural time differences, head filtering).
- Width or placement in combinations, Generals, Crescendo, MIDI assignments or the Console.
- User controls for the pedal boost or the distance constants.

## Anti-goals

- Clicks or restarted notes when width or placement changes.
- A loudness change from moving the width slider, or from a centred manual at middle height and depth
  (gain and EQ are neutral there).
- Missing the engine's render-time budget at 2000 pipes.

## Approaches

1. **Placement on the keyboard's bus, spread per note (chosen).** Pan is computed per pipe at note start;
   EQ, delay, gain and reverb send act once per keyboard bus in Rust. Real delay and filtering, the same
   in both modes, width audible on held notes. Costs an engine change and rebuild.
2. Everything in Python at note start. No Rust change, but no EQ, uneven delays of a few milliseconds and
   width heard only from the next note.
3. Spatial simulation per pipe. Better on headphones, much more CPU in tutti, worse on speakers.

## Pipe panorama

Scale -100 (left) .. 100 (right), by MIDI note number (not footage):

- magnitude `m = max(1, (96 - note) // 2 + 1)` for notes up to 96, 1 above: 96 and 95 are at 1, 94 and 93
  at 2, ... 36 at 31; lower notes keep growing.
- side: even notes (the C side) left, odd notes (the C# side) right.
- width `w` (-100..100): `w >= 0`: `m' = m + 70 * w / 100`; `w < 0`: `m' = m * (1 + w / 100)`, so -100
  brings every pipe to the centre.
- `pan = clamp(side * m' + keyboard_offset, -100, 100) / 100`.

Mixtures pan by the played note, like any pipe. The engine's balance law gets a power compensation
(`sqrt(2 / (L^2 + R^2))`), so a panned pipe is as loud as a centred one (Claude's call).

The synth's own random stereo placement (`pan_spread`, wider towards the top) is removed: the new scheme
replaces it. Stereo sample recordings keep their own image; the pan is applied on top, so width -100
centres the pipe's position but does not make a stereo recording mono.

A width change reaches held notes: a new engine command sets a sounding handle's pan with a short ramp
(about 20 ms). Releasing pipes keep their pan.

## Keyboard placement

Three combo boxes on each Keyboards card (English like the rest of the UI):

| setting | options | default |
|---|---|---|
| Left-right | Left, Center, Right | Center |
| Height | Bottom, Middle, Top | Middle; Bottom for a Pedal keyboard |
| Depth | Near, Middle, Far | Middle |

The effects below are starting values, to be tuned by ear; they live in one numpy-free module
(like `sound/expression.py`). Height and depth add up (dB and milliseconds add; reverb send is depth only).

| option | gain | low shelf (200 Hz) | high shelf (4 kHz) | delay | reverb send | pan offset |
|---|---|---|---|---|---|---|
| Left / Center / Right | | | | | | -35 / 0 / +35 |
| Bottom | 0 dB | +1 dB | -1.5 dB | 0 ms | | |
| Middle (height) | 0 dB | 0 dB | 0 dB | 1.5 ms | | |
| Top | -0.5 dB | 0 dB | +1.5 dB | 3 ms | | |
| Near | +1.5 dB | 0 dB | +1.5 dB | 0 ms | 0.7 | |
| Middle (depth) | 0 dB | 0 dB | 0 dB | 4 ms | 1.0 | |
| Far | -2.5 dB | 0 dB | -4 dB | 8 ms | 1.5 | |

Reverb send scales what a keyboard feeds into the reverb; the dry path and the Engine tab's dry and room
levels work as before. With no reverb chosen it has no effect.

## Pedal boost

A keyboard of type Pedal gets +4 dB overall and +4 dB low shelf below about 200 Hz, added on top of its
placement. A voice shared with a manual is boosted only when played from the pedal. This raises the
chance of the limiter engaging in tutti; if its lamp lights often, lower these values or the master.

## Data and UI

- `Voice.width` (int, default 0), saved only when not 0. One value per voice, shared by every keyboard
  that carries it. Model-only change with a deferred save, like the synth parameters.
- `OrganKeyboard` gets three optional placement fields, saved only when they differ from the type's
  default, so existing profiles get the defaults (pedal at the bottom, centre). Profile version 7.
- Registers voice row: a horizontal slider with its value; double-click resets to 0; the mouse wheel is
  ignored so the page scrolls (as for the other inputs). Rows of a shared voice stay in step.

## Engine

- Protocol: voices carry `width`; a new placement message (per keyboard: the three options and whether it
  is a pedal) is also part of `FullSync`. It must not go through `KeyboardsChanged`, which restarts the
  held notes of a changed keyboard.
- Rust bus: low and high shelf (bypassed when flat), a preallocated delay line (up to 20 ms at the highest
  sample rate; a change cross-fades between taps, no pitch glide), a reverb send gain feeding a separate
  send sum. No allocation on the audio thread.
- A delayed bus must keep running until its delay line has drained, although untouched buses are skipped
  today.
- `API_VERSION` / `REQUIRED_API_VERSION` 7 -> 8.

## Testing

- Pan formula: the note pairs, width -100 / 0 / 100, keyboard offset and clamping.
- Core: width and placement changes restart no notes and reach held ones; FullSync carries both.
- Rust: delay length and drain after silence, shelf gains, send gain, pan ramp, power compensation.
- App: persistence and defaults (old profiles, pedal), the slider and combos, `tests/test_refresh_scopes.py`.
- By ear: tutti before and after, on headphones and speakers. This is the real acceptance test.

## Left to the builder

Module and message names, filter implementation, the placement of the slider within the row, and whether
the unused synth static slot for pan is kept (zero) or removed.
