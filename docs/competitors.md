# Competitors and gaps

Snapshot of 2026-12-26, ORGANizer 0.2.0. A planning note, not user documentation.

How to read it: what is said about other products is what their makers claim; none
of them was tested. "Not found" means not found in the pages listed here, not that
the feature does not exist. Prices and versions age quickly, so check the links
before relying on them.

## Summary

ORGANizer is strong as a **console** and clearly behind as a **sound engine**.

Recommended direction: an "intelligent console" (harmonizer, filling in missing
voices, easy setup) instead of chasing sample players in everything. Masterpiece
is free and claims very broad sample set support, so one more sample player would
find it hard to stand out.

## What is already good

- **Console:** 10,000 combinations per set, divisionals, Generals, Crescendo
  configurations, bass and melody couplers, R/M/A/F/C/O switches, second console
  window, concert mode, recording.
- **MIDI:** assignment by pressing the control, many message types, lamps, splits,
  setup wizard.
- **Flexibility:** synthesizer and sampler in one program; works on its own or as
  the console of another program.
- **Sample realism (basics):** releases chosen by how long the key was held,
  multiple loops, recorded tremulant, mechanism noises.

## What is missing most

Complexity: **S** small, **M** medium, **L** large, **XL** a project of its own.
The order is the priority.

| # | Gap | Complexity | Notes |
|---|---|---|---|
| 1 | Code signing and an installer | S-M | A barrier at the very first start; the certificate costs money |
| 2 | Tutti/Sforzando pistons, Zimbelstern and similar, metronome | S-M | Cheap and visible |
| 3 | Voicing for samples: EQ and pan per voice | M | Today mostly volume, tuning, release and width |
| 4 | Lower RAM use (compression, release streaming) | L | Masterpiece claims both; Hauptwerk deliberately does not stream from disk |
| 5 | Wind model | L | Matters for a "living" sound; tuning it by ear will be harder than the code |
| 6 | Microphone perspectives with a mixer, multichannel output, ASIO | L (ASIO alone: M) | For users with larger audio setups |
| 7 | Import of GrandOrgue organs and of non-compacted Hauptwerk definitions | L / S-M | Smaller gain than first assumed, see below |
| 8 | Console that looks like the original instrument | XL | A strong point of the sample players |
| 9 | Synthesis at Organteq's level | XL | Physical modelling, per-pipe voicing |

Further down: velocity and sustain (S-M), undo (M), other interface languages (M),
remote control from a phone (M), Linux/macOS (L), VST plug-in (XL).

Not found in ORGANizer's code when this was written: ASIO, metronome, sostenuto,
tutti, Zimbelstern, undo.

**About the GrandOrgue import.** It was first rated as opening many more organs;
a later check does not support that. The only candidates found without a
Hauptwerk version are [Lars Palo's free Swedish organs](http://familjenpalo.se/vpo/download),
and even for them it is only that no such version was seen. Piotr Grabowski
publishes all sets for Hauptwerk and some also for GrandOrgue. Not all producers
on the [GrandOrgue list](https://github.com/GrandOrgue/grandorgue/wiki/Sample-Sets)
were checked. The gain is mostly a few free instruments and convenience for people
who already have GrandOrgue sets.

## What the others do not do

Not found in the material below:

1. **A missing stop made with the synthesizer and matched to the sample set**, and
   fitting a synthesizer voice to a recording. The most interesting differentiator;
   it still has to be judged by ear.
2. **Confirmed two-way state:** a change applies only when the device echoes it,
   otherwise it is rolled back.
3. **Built-in harmonizer** (planned: you play the melody, it handles the harmony
   and the rest of the instrument). Complexity L, or XL if it should sound like a
   good organist.

**Composite organs from several sample sets** are less unique than the root README
suggests, because Masterpiece mentions them too. The advantage may be that here
they are put together by clicking in the program.

## The competitors

### Hauptwerk

<https://www.hauptwerk.com/>

The site refused automated access (HTTP 403). The notes come from the local
Hauptwerk v7 installation and user guide.

- Commercial sample player for Windows and macOS, in Lite and Advanced editions.
- Advanced edition only: real-time voicing, surround and multichannel output with
  an audio mixer, up to four output perspectives per rank, impulse response
  reverb, multiple monitors, a wind supply model.
- ASIO on Windows.
- Does not stream samples from disk, by design.

### GrandOrgue

<https://github.com/GrandOrgue/grandorgue> ([wiki](https://github.com/GrandOrgue/grandorgue/wiki),
[changelog](https://github.com/GrandOrgue/grandorgue/blob/master/CHANGELOG.md),
[sample sets](https://github.com/GrandOrgue/grandorgue/wiki/Sample-Sets))

- Free, open source (GPL v2 by the README badge), sample based. Windows, Linux,
  macOS.
- Its own organ definition files; lossless compressed samples; surround sets.
- Audio: ASIO, JACK, PipeWire, PortAudio, RtAudio.
- Convolution reverb, temperaments, built-in tremulants, swell-box equalizer.
- Audio and MIDI recording, MIDI file player, combinations with YAML export,
  metronome.
- Interface translated into several languages, Polish included.
- Not found: disk streaming, microphone perspectives (as a feature), wind model.

### Masterpiece

<https://masterpieceorgan.com/> ([manual](https://masterpieceorgan.com/docs/),
[source](https://github.com/bonninr/masterpiece)); manual version 0.11.0.

- Free, open source (GPL-3.0). Windows, macOS, Linux, Raspberry Pi, Android, iOS;
  VST3, AU and LV2 plug-in.
- Claims to play Hauptwerk, GrandOrgue and jOrgan organs, also straight from RAR
  packages. Encrypted sets are not supported.
- Lossless compression in memory and release streaming (claimed 4.5x less RAM on
  its reference set).
- Wind model, tremulants, enclosures, per-rank and per-pipe EQ, pan, detune.
- Mixer with up to 64 outputs, room and headphone correction, limiter.
- Composite organs from several sample sets, split keyboard, built-in Crescendo,
  generals and a sequencer.
- MusicXML score panel, practice mode, MIDI and audio recorders, metronome, tuner.
- Web console in a phone browser; HTTP, SysEx and OSC control.

### Organteq 2

<https://www.modartt.com/organteq_overview> ([features](https://www.modartt.com/organteq_features),
[physical modelling](https://www.modartt.com/organteq_physical_modeling),
[manual](https://www.modartt.com/user_manual?product=organteq&lang=en))

- Commercial, 269 EUR (upgrade from version 1: 29 EUR). Windows, macOS, Linux;
  standalone and VST/VST3/AU/AAX.
- Physical modelling, no samples; about 30 MB installed.
- Voicing per stop and per pipe; tremulant inside the model; action noises.
- Convolution reverb with own impulse responses; up to 8 output channels.
- MIDI learn, mono couplers, 24-step Crescendo, Tutti, combinations, detachable
  touch-friendly jamb views, undo/redo, MIDI file player with audio export.
- Three manuals and pedal, about 75 stops; 56 built-in organs.

### Sweelinq

<https://www.sweelinq.com/> ([plans](https://www.sweelinq.com/plans/),
[organs](https://www.sweelinq.com/organs/),
[requirements](https://www.sweelinq.com/requirements/))

- Subscription: a free tier with one rotating organ, Standard 12.99 and Premium
  16.99 a month (10.99 and 14.99 paid yearly; the currency is presumably EUR),
  14-day trial. Windows, macOS, Linux.
- About 25 organs (NL, DE, FR) sampled by the vendor, all included.
- Wind model, convolution reverb with front and rear positions, recorded tracker
  and blower noises.
- Requires at least 12 GB of RAM. Disk streaming is not mentioned.

## Automatic harmonizer

No source above mentions one.
