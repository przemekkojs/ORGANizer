# Floating Division and accessories

2026-12-29.

"(owner)" marks what the owner asked for or decided. "(call)" marks a choice
made while writing this document; any of them may be overturned.

## Intent

The "Accessoires" sections only hold the Tremolo. The owner wants the extras of
a large organ (bells, celesta, xylophone, bass drum, Zimbelstern, Orage) and a
fixed Floating Division with high-pressure reeds (Chamades, Tubas) that ride
over the whole instrument.

## Goals

- Seven accessories, switched per keyboard, each existing once per instrument.
- A Floating Division with Chamade 16', 8', 4' and Tuba 8', 4', coupled to any
  keyboard.
- All of it playable without any sample in Synth mode; Chamades and Tubas also
  without samples in Sampler mode.

## Non-goals and anti-goals

- No new notes or signals to the external program (Hauptwerk) (owner).
- No super or sub couplers for the Floating Division (owner).
- No pistons, Tutti or Random Voices reach accessories or the Floating Division
  (owner).
- Anti-goal: an accessory heard twice because two keyboards switch it on.
- Anti-goal: an octave coupler doubling an accessory or a floating stop.
- Anti-goal: the new reeds dull or harsh. They are very loud and still round.
- The user manual is not updated (only on request).

## Approaches

1. **One shared section in the sound engine (chosen by the owner).** Each
   floating stop and accessory has the set of keyboards that play it; the engine
   sounds each pitch once. Only the built-in engine plays it.
2. The same, plus floating notes on a reserved MIDI channel for Hauptwerk. Costs
   a channel and Hauptwerk setup, and cannot express per-keyboard accessories.
   It can be added to 1 later.
3. The Floating Division as a hidden seventh keyboard. Must be excluded in many
   places, the coupler protocol has room for six keyboards only, and it does not
   solve accessories.

## What exists in every instrument

Every profile, old and new, has the Floating Division and the accessories. They
cannot be added, removed, renamed or given a keyboard of their own (owner).

### Floating Division

| Stop | Character (owner) |
|---|---|
| Chamade 16', 8', 4' | horizontal trumpets: very sharp, bright, "sawing" |
| Tuba 8', 4' | broader, jovial, surrounding rather than cutting |

- **Coupler** per keyboard, pedal included: unison only (owner).
- Both kinds are loud enough to cover the rest of the instrument playing tutti,
  and stay round (owner). Acceptance: a chord on Chamade 8' or Tuba 8' is at
  least as loud (RMS, before the limiter) as the same chord on the tutti of the
  large ready instrument (call). Final levels are tuned by ear.
- The master limiter will duck the instrument under them; that is accepted as
  part of "covering" it, without audible pumping or distortion (call).
- Placement: high, far, centre, inside the instrument (owner). "Far" today is
  quieter and duller, so the reeds' level and brightness compensate for it.
- Each stop's sound parameters can be edited like any synth voice (where the
  edition has voice parameters), and it can be given a sample like any voice.
  Without a sample it is synthesized in both modes (call, told to the owner).
- No swell box, no tremolo (call, told to the owner).

### Accessories

All are switches in a keyboard's "Accessoires" section (owner). Keys are MIDI
notes; C = 36, c = 48, c3 = 84, c4 = 96.

| Accessory | Keyboards | Keys that play it | Sounds | Behaviour |
|---|---|---|---|---|
| Zimbelstern | manuals and pedal | none | little bells, random, turning | from switch-on to switch-off (owner) |
| Orage | pedal only (owner) | none | 2-3 sub-bass pipes together (C, C#, D), a rumble | from switch-on to switch-off (call, told to the owner) |
| Glocken | manuals | c..c3, 48..84 (owner) | music-box bells | struck, rings out |
| Celesta | manuals | whole compass (owner) | softer bells | struck, damped on release (call) |
| Xylophone | manuals | 48..84 (call: "like Glocken") | wooden bars | struck, short |
| Grancassa | pedal only (owner) | pedal's lowest octave, 36..47 (owner) | one orchestral bass drum, any of those keys | one hit per press |
| Tubular bells | manuals and pedal (owner) | manuals 48..79 (c..g2); pedal 36..67 sounding the bell one octave up (owner) | tubular bells | struck, rings out |

- Keys outside a range are silent for that accessory.
- Sounding pitch against the key: Glocken and Celesta one octave up (4'),
  Xylophone one octave up, tubular bells at pitch (call).
- Orage's sub-bass pipes are 16'. (call)
- Zimbelstern, Glocken, Celesta, Xylophone, Grancassa and the bells sound from
  the Floating Division's place; Orage from the pedal's (call).
- Levels are chosen to sit with a mezzo-forte registration (call).

## Playing rules

- **What plays a floating stop or an accessory:** the keys that reach a keyboard
  at unison. That includes its own keys, unison couplers between keyboards, the
  General Coupler and the bass/melody couplers. Octave couplers, including a
  keyboard's own, add nothing. A keyboard whose own unison is switched off does
  not play them with its own keys (call).
- **Once per instrument:** the same stop or accessory at the same pitch sounds
  once, however many keyboards ask for it. It stops when the last of them lets
  go; no new strike while one still holds it (owner: "one per instrument").
- Zimbelstern and Orage sound while any keyboard has them on.
- Transposer and Sostenuto of the playing keyboard apply.
- A/F/R/M and C/O, general and per keyboard, never silence them. Neither do the
  cancellers of the keyboard they are coupled to (owner).
- The General Coupler never couples the Floating Division to anything (call,
  told to the owner).

## Registration

Floating stops, floating couplers and accessory switches behave like the
Tremolo does today:

- A hand state, a Crescendo contribution and a General override; stored in
  Generals, Crescendo stages and combinations, with a section for them in both
  matrices (owner).
- Divisionals include the keyboard's accessories, not its floating coupler
  (call).
- Pistons and RV leave the hand state in place (owner: never switched on by
  them).
- Cancel, Reset and Panic switch them off.
- MIDI-assignable, with the same lamp feedback as the Tremolo.
- The built-in recorder records and plays them like other registers (call).
- No protocol note: the external program hears of one only through an explicit
  MIDI assignment (call).
- When the built-in engine is not playing (mode off), they are shown as
  "(Unavailable)" (call).

## Console

- A "Floating Division" panel in the main Console window (owner): the five
  stops and one coupler switch per keyboard.

```
┌ Floating Division ──────────────────┐
│ [Chamade 16'] [Chamade 8'] [Ch. 4'] │
│ [Tuba 8']     [Tuba 4']             │
│ Couple to:  [I]  [II]  [III]  [Ped] │
└─────────────────────────────────────┘
```

- Accessories appear in each keyboard's Accessoires grid beside the Tremolo,
  and in Registers' "Accessoires" section. Only those that fit the keyboard's
  type are shown.
- Where the panel goes in the layout is the builder's choice, within the
  existing fit rules (tile sizes, narrow screens).

## Samples

In Synth mode everything is synthesized and no sample can be given to an
accessory. In Sampler mode (owner: both routes):

- From the voice library: pick an imported voice for an accessory or a floating
  stop.
- From plain WAV files: one file for Zimbelstern (played in a loop) and one for Grancassa; a set of
  files, one per note and named by note, for Glocken, Celesta, Xylophone and
  bells. Missing notes are taken from the nearest given note (call). The files
  are copied into the library folder (call). Sample files are untrusted data and
  are only read.
- Orage takes a library voice or one WAV file per pipe (call).
- An accessory without a sample is "(Unavailable)". There is no synthetic
  Zimbelstern in Sampler mode (owner), and the same for the other accessories.

## Editions

- Present in every edition that has a sound engine, including a synth-only one;
  they do not count against the voice limit (call). Controller-only editions do
  not show them (call).

## Constraints

- The percussive sounds are generated by the program; no recording is shipped.
- Existing layer rules hold: `midi/` and `sound/` stay Qt-free, `sound/` does
  not import `organizer` or `midi`, the app process imports no numpy.
- A synth-only engine build has no sample playback today, and the synthesizer
  plays only held, looped tones: decaying strikes need one or the other.
- All 256 user voice IDs and their protocol notes stay the user's.
- Stored profiles gain the new state additively (profile version 15); older
  profiles open with everything off.
- Ready instruments and imported sample sets work unchanged.

## Left to the builder

Model and module layout, engine messages and how unison reach is carried from
the driver, how percussion is synthesized and played, the WAV import dialog, and
tuning of the timbres (checked by rendering WAV files and by the owner's ear).
