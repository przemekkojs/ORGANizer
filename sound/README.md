# sound

Built-in sound engine. Qt-free; never imports `organizer` or `midi`. It runs in
its own process and is driven only by the messages in `protocol.py`. Audio is
rendered by the Rust crate `native/organ_engine` (Python module `organ_engine`):
build it with `python tools/build_engine.py`; `--check` tells whether the build
is current.

## Pipes and voices

- `pipes.py`: `VirtualPipe(note, footage, sample_rate, params=None, tuning)` and one
  subclass per voice type (`PIPE_CLASSES`: flute, string, principal, mixture,
  reed). `make_sound()` returns one band-limited period (`TABLE_SIZE` float32
  samples, peak 0.9) built with a single `np.fft.irfft`; inaudible pipes
  (above 0.45 x sample rate) return an empty array.
- `frequency.py`: pitch from MIDI note and footage (8' = concert pitch).
- `tuning.py`: `Tuning(a4, temperament)` is frozen; `key_cents` is 0 on every A,
  `pipe_frequency(note, footage)` scales the tempered key to the footage.
  `expression.py`: `swell_params(value)` (`None` = open) and `DEFAULT_TREMOLO`
  (both numpy-free).
- `voice.py`: `Voice(voice_id, name, voice_type, footage, sample_rate, synth=None)`
  caches one `SynthPipe` per note (`pipe(note)`); `update(...)`, `set_tuning`,
  `set_sample_rate` drop the cache; `set_synth(params)` returns `True` only when
  a mixture's chorus count changed (the pipes must be rebuilt). `pipes.py` (the
  old single-table pipes) stays for `tools/dev/render_synth.py --legacy`.

## Synthesizer (`synth/`)

A pipe is four band tables (harmonics 1 | 2-4 | 5-10 | 11-32, 2048 samples)
plus a static vector of 23 per-pipe constants (type voicing x pitch scaling x
deterministic jitter), rendered by the Rust `SynthSource` (one phase, four
interpolated table reads, per-band envelopes with attack overshoot, band-passed
noise and chiff, drift, panning). Everything the user can change is a per-voice
live block of 12 floats (`ParamTable`, block index = voice id), glided on the
audio thread, so changes are heard on held notes without a rebuild.

- `balance.py` (numpy-free): every pipe is normalised to its type's level, so
  its pitch is weighed here (by ear, design of 2026-12-29). Above 261.63 Hz a
  pipe loses 4.5 dB per octave; harmonics above 2 kHz lose a further 2.25 dB per
  octave; below 130 Hz (full an octave lower) harmonics 2..6 get a floor
  (-12..-28 dB of the fundamental) and +3 dB, added after normalising.
- `layout.py` (indices, mirrors `synth.rs`), `voicing.py` (per-type constants
  and spectra; the file voicing edits go to), `params.py` (`PARAM_SPECS`,
  `clean_params`, `clean_overrides`, `live_block`, `choruses_for`), `presets.py`
  (`suggest`, `effective_params`: the sound a stop name suggests), `mixture.py` (composition and
  breaks), `variation.py` (`pipe_random(voice, rank, note)`): numpy-free, so the
  app can import them. `pipe.py` (numpy): `build_pipe_data`, `SynthPipe`.
- Changing type, footage, `detune_cents`, `quint`, `nasal` (built into the pipe
  tables) or a mixture's chorus count rebuilds the voice's
  sources (`NativeMixer.remove_sources`; held notes restart); everything else is
  a live block update. `SoundEngineCore.idle(budget_s)` builds and uploads the
  pipes of drawn voices (notes 36..96) ahead of the first key, 4 ms at most per
  pass, only while the inbox is empty.
- `tools/dev/render_synth.py`: offline 24-bit WAV renderer through the same core,
  mixer and engine (`--type principal --notes 36,60 --vary brightness=0.2,0.8`,
  `--legacy` for the old tables); `index.txt` records the commit and the SHA-256
  of `voicing.py`.

## Mixing

- `sources.py`: `TableData` (table, attack, release), `SynthData` (tables, statics, block, sample rate) and `Layer` (source key,
  builder, rate, gain, pan, release limit); a pipe's `layers()` returns what it plays.
- `native.py`: `load_native()` / `create_engine()` import the build from
  `native/organ_engine/build/site` and check `API_VERSION` (13)
  (`NativeEngineUnavailable` otherwise); `source_hash()` detects stale builds.
- `native_mixer.py`: `NativeMixer(engine, sample_rate, max_polyphony)` with
  `note_on(key, pipe, gain=DEFAULT_GAIN, pan=0.0)`, `set_pan(key, pan)` and
  `set_release_limit(key, release_limit_ms)` (held keys),
  `set_placement(keyboard_id, cues)`, `note_off`, `release_all`,
  `set_master`, `set_max_polyphony`, `prepare(pipe)` (upload without starting),
  `set_param_block(block, values, glide=True)`, `set_modulation(keyboard_id, swell,
  tremolo)`, `release_bus`, `remove_sources(predicate)` and `close`. Each
  keyboard gets the lowest free bus; `release_bus` on a removed keyboard resets
  it and frees it for reuse.
  Keys are `(keyboard_id, voice_id, note)`; each source is uploaded once.
- `native/organ_engine`: wavetable sources, voice slots (beyond the polyphony
  limit releasing ones are stolen first, then the oldest sounding one, with a
  short fade), one bus per keyboard, limiter, and a fixed pool of render
  threads. The Rust `Engine::render` never allocates, frees or takes a blocking
  lock; the Python `render` runs without the GIL and adds one small
  buffer-descriptor allocation and an uncontended read lock, and waiting on the
  render threads yields the CPU after 20 us.

## Treble filter and analysis

A high shelf (RBJ, slope 0.5; centre 1-10 kHz, cut 0-18 dB, `Engine.set_treble`)
acts on the sum of the buses and on the reverb send; `treble.response_db` is the
same curve for the app's drawing. The synthesizer's only: Sampler mode sends a
cut of 0. `Engine.set_tap(True)` copies dry mono (before the reverb is added,
after the dry gain), reverb mono and the output's left and right into a
preallocated ring that `read_tap` empties; a full ring drops. While the app
watches, the process sends `Analysis` every 50 ms: 96 logarithmic bands
(30 Hz - 16 kHz, 4096-point Hann window, floor -90 dB) and the L/R peaks.
`API_VERSION` 15 (filter) and 16 (tap).

## Placement

`spatial.py` (numpy-free) holds every number: `pipe_pan(note, width, offset)`
(C side left, C# side right, one step of 100 further out per note pair below 96;
width 100 adds 70, width -100 is the centre) and `bus_cues(Placement)` (gain,
200 Hz and 4 kHz shelves, delay, reverb send, pan offset; a pedal keyboard gets
+4 dB and +4 dB of bass). The pan is per pipe: `Engine.start(..., pan)`, and
`set_pan(handle, pan)` moves a sounding one over 20 ms. Synth pipes on a
pedal keyboard play `PEDAL_SYNTH_GAIN_DB` (+3 dB) louder still; samples do not. The engine's balance law
keeps the power of a centred pipe. The rest is per keyboard bus
(`BUS_LOW_SHELF`, `BUS_HIGH_SHELF`, `BUS_DELAY` up to 20 ms, `BUS_SEND`, and
`BUS_GAIN`); the delay changes by cross-fading, without a pitch glide.

## Protocol and core

- `protocol.py`: frozen, picklable messages. App -> engine: `VoiceAdded`,
  `VoiceChanged`, `VoiceRemoved`, `KeyboardsChanged`, `DrawnState`,
  `NoteEvent`, `SettingsChanged` (sample rate, polyphony, master, pedal
  volume, high-note slope, treble filter), `AnalysisWatch`/`Analysis`,
  `AudioConfigChanged` (device, buffer size, driver), `ReleaseAll` (release
  every pipe and forget held notes; voices, keyboards and the drawn state
  stay), `TuningChanged` (A4, temperament), `ModulationChanged` (per keyboard
  `KeyboardModulation`: swell, `None` = open; tremolo), `PlacementChanged` (per
  keyboard `KeyboardPlacement`; voices carry their `width`), `Shutdown`, `FullSync`
  (also `tuning`, `modulation`, `mode`, `reverb`, `placement`), `ReverbChanged(reverb_id, dry, room, width)`
  (bank id `none` / `builtin:<size>` / `library:<id>`, levels 0..100, width 0..200). Engine -> app: `Stage`, `Ready`, `Failed`
  (fatal), `StreamStatus(open, error, driver)`,
  `Stats(active_pipes, underruns, limiter_active)`.
- `core.py`: `SoundEngineCore(mixer_factory)` with `handle(message)`; what
  sounds is held notes x drawn voices of the keyboard on that channel. It holds
  the current `tuning` and passes it to every `Voice`. `_install_mixer()` is the
  only place that replaces the mixer (sample-rate change, tuning change,
  `FullSync`); it frees the
  old sources and reapplies the modulation. The reverb lives in the engine and
  outlives a replaced mixer: the core sends the impulse only when the room or
  the sample rate changed (`reverb_resolver(id, rate)` -> `(left, right)` or
  `None`; unknown ids mean no reverb) and the levels only when they changed.

## Floating Division and accessories

Voices 256 and up are fixed (`section.py`). The app sends which are on and which
keys feed each (`SectionChanged`), and the notes reaching a keyboard at unison
(`UnisonNote`); `section_core.py` sounds every pitch once, however many
keyboards ask for it, and the drones (Zimbelstern, Orage) while they are on. The
floating bus stands high, far and in the centre; Orage plays on the pedal
keyboard's bus. Percussion (`percussion.py`) and accessory WAV sets
(`section_samples.py`) are `PcmData` sources (`Engine.add_pcm`, `API_VERSION`
14); Chamade and Tuba are synth voices with their own presets and a gain that
lets one chord match the large instrument's tutti. `python -m
tools.dev.render_section` renders them.

## Reverb

`organ_engine` has one stereo partitioned-FFT convolver (partition = `BLOCK`
= 1024 frames, so the wet signal is ~21 ms late), after the bus sum and before
master: `out = dry * sum + room * convolve(sends)`, where each bus adds itself
times its send to `sends`. `reverb/spec.py`
(`ReverbSpec`, `BUILTIN_SPECS`), `reverb/generate.py` (`generate_impulse`:
band-split noise with an RT60 per band plus five short mid-band side-wall
reflections per channel at 11-79 ms, deterministic, unit energy, at most
10 s) and `reverb/bank.py` (`ReverbEntry`, `builtin_entries`). Changing the room
cross-fades (50 ms plus one partition). The wet signal then goes through a
mid/side width (`Engine.set_reverb_width`, 1.0 = unchanged, 0 = mono; above 1
only the side signal above 300 Hz is boosted).

## Process

- `entry.py`: `run(inbox, outbox, settings, backend_factory=None,
  engine_factory=None)`, the light spawn target (the app never imports numpy or
  the native module); it calls `process.run_sound_process`.
- `process.py`: the main thread creates the engine, opens and closes the audio
  backend (`SoundDeviceBackend` or an injected one) and sends `Stage`s, a
  `StreamStatus` per open attempt, `Ready`, then `Stats` every `STATS_INTERVAL`
  (0.25 s); a control thread is the only one touching the core and mixer; the
  audio callback only calls `engine.render`. A new device, buffer size, driver
  or sample rate reopens the stream in the same process. A failed open or a
  stream that stops by itself leaves the process alive and silent until
  `AudioConfigChanged`, a new sample rate or `Shutdown`; `Failed` (a startup
  error or a render panic) ends it.
- `devices.py`: `list_output_devices()` returns `"<name>, <host API>"`;
  `resolve_output_device(name, sd)` maps a saved (qualified or bare) name to a
  PortAudio index.
- `settings.py`: `SoundSettings` / `SoundSettingsStore` (JSON, clamped);
  `driver` is `"shared"` or `"wasapi-exclusive"`; `max_polyphony` defaults to
  2048. `save` keeps a legacy `"enabled"` key until the app's migration drops it.
- Exclusive mode: a WASAPI exclusive stream. If it fails to open, the app saves
  shared and sends `AudioConfigChanged`.

## Sampler

- `sample_pitch.py`: playback rate and layer gain (`SAMPLER_GAIN_DB`), numpy-free. A layer's recorded pitch
  is ignored (celeste detunes survive) unless it is 50 cents or more from its slot, after removing the
  source A4 and temperament: then `retune_cents` plays it at the slot pitch (sets reuse samples across
  slots, e.g. Lipiny).
- `samples.py`: `SampleSpec` (hashable: one loaded source = one bank entry),
  `SourceRef`, `plan_voice` (a `.voice` file -> layers).
- `sampler_voice.py`: `SamplerVoice` / `SilentVoice` / `SampledPipe`.
- `sample_loader.py`: `SampleLoader` thread plus worker pool. A job is the
  full desired set of sampler voices, diffed against the bank: free first,
  RAM estimate (refuse), load with abort / cancel / supersede, and a sticky
  lock warning. Results come back as `SamplesLoaded` events to the control
  thread; `LoadProgress` / `LoadFinished` / `SamplerStatus` go to the app.
- Protocol: `VoiceSample` on `VoiceAdded`/`VoiceChanged`, `SamplerConfig`,
  `LoadCancel`, `LoadProgress`, `LoadFinished`, `SamplerStatus`.
- Rust (`native/organ_engine`): `sample.rs` (packed 16/24 bit, cubic
  interpolation, loop crossfade baked at load, phase-aligned release),
  `sample_load.rs` (WAV range reader), `sample_mem.rs` (`VirtualAlloc`,
  `VirtualLock` with working-set growth); `Engine.add_sample`, `API_VERSION` 3.
- Release limit: `Engine.start(..., pan, release_limit_ms=0.0)` and
  `Engine.set_release_limit(handle, release_limit_ms)` (held instances only)
  end a recorded release at the limit, in milliseconds at the output whatever
  the playback rate: a linear fade over its last half. 0 is the full release,
  and a limit the recorded release fits in changes nothing. Tables, synth pipes
  and samples without a recorded release ignore it.
- Several loops and dry instances (`API_VERSION` 12): the `add_sample` dict may
  list `loops` of `(start, end, crossfade)`; with two or more, the source picks
  the next loop at random after each jump, and each loop keeps its own baked
  crossfade. `Engine.start(..., lfo=False)` leaves an instance out of the bus
  tremolo (recorded tremulants and noises).
- Releases by key duration (`API_VERSION` 11): the `add_sample` dict has
  `short_releases` (`max_hold_ms`, file range, rate and crossfade), each with its
  own phase alignment. The source counts how long it was held and at key up takes
  the first short release with `max_hold_ms >= held`, else the long one; the
  release limit applies to the one chosen. A short release that cannot be read is
  left out.
- The idle pump in `process.py` keeps commands (and source frees) draining
  while no stream is open.

## Measurements

Reverb cost (`ORGANIZER_PERF=1`, same machine, 2000 pipes, 512 frames, Room
35 %), p50/p99/max against 0.94/1.31/1.96 ms without: Small 1.07/1.46/2.26 ms,
Medium 1.19/1.91/3.75 ms, Large 1.43/2.00/4.44 ms (period 10.67 ms), i.e. about
0.5 ms per block (~5 % of one buffer period) for the 7.7 s impulse.

2026-12-16, Intel Core i7-9700KF (8 cores, 8 threads), Windows 10 19045,
release build of `organ_engine`, 48000 Hz, 60 s per run, silent. Load: 200
table sources of 65536 float32 (52 MB). Other programs were running and may
have loaded the machine or held a device (Hauptwerk, loopMIDI, Avast, Google
Drive; about 4 % CPU when checked).

`tests/sound/test_engine_perf.py` (`ORGANIZER_PERF=1`, offline, 2000 pipes,
512 frames, 8 threads): p50 0.856 ms, p99 1.930 ms, max 3.236 ms.

`tools/dev/engine_dropout_check.py` could not open the default output ("USB Audio
CODEC", probably in use by another program): all three loads failed in shared
mode (`Device unavailable [PaErrorCode -9985]`) and in wasapi-exclusive mode
(`Invalid device [PaErrorCode -9996]`). The lines below are from a second "USB
audio CODEC" output chosen with `--device` (shared: MME; exclusive: WASAPI).

| driver | buffer / pipes | result |
|---|---|---|
| shared | 512 / 2000 | `underruns=0 p99_render_ms=1.262 max_render_ms=1.723 threads=8` |
| shared | 256 / 1000 | `underruns=0 p99_render_ms=0.422 max_render_ms=1.025 threads=8` |
| shared | 128 / 500 | `underruns=0 p99_render_ms=0.184 max_render_ms=0.364 threads=8` |
| wasapi-exclusive | 512 / 2000 | `underruns=0 p99_render_ms=1.041 max_render_ms=1.234 threads=8` |
| wasapi-exclusive | 256 / 1000 | `underruns=0 p99_render_ms=0.345 max_render_ms=0.416 threads=8` |
| wasapi-exclusive | 128 / 500 | `underruns=0 p99_render_ms=0.161 max_render_ms=0.323 threads=8` |

No underruns at 512 / 2000 in shared mode, so the default `max_polyphony` is
2048 (saved settings keep their value).

Synth pipes (plan 7), 48000 Hz, 512 frames, 1000 sounding pipes of mixed types
with noise and chiff, auto threads (same machine, other programs running):
Rust test `perf_1000_synth_instances_512_frames`: p50 1.446 ms, p99 2.478 ms
(23 % of the 10.7 ms period), max 6.987 ms; `tests/sound/test_synth_perf.py`
(`ORGANIZER_PERF=1`, through Python): p50 2.253 ms, p99 3.970 ms (37 %), max
6.071 ms.

`Stats.peak` (engine -> app, 4x per second): the loudest output sample since the previous `Stats`, taken before the limiter (1.0 = 0 dBFS; above `0.891` the limiter is working). Rust `StatsSnapshot.output_peak_milli` is read-and-reset by `Engine.stats()`; `API_VERSION` 6.

### Harmonics above 32

A type with `SpectrumParams.upper_db` (reed) also gets harmonics 33..128 (`layout.UPPER_HARMONIC`), at the
formula's level plus that many dB, inside the fourth band table, so it costs nothing while playing; only building
the tables is slower. Low reed notes need them: at 65 Hz harmonic 32 is only 2.1 kHz.
On the recorded reed (held notes, every third) `upper_db=-18` moved primary/secondary from 2.12/1.93 to
1.60/1.62 without any refit; a refit after that did not beat it (2026-12-22).

## Voice fitting

`tools/voice_fit` fits the per-type steady-state spectrum constants of `sound/synth/voicing.py`
(`SpectrumParams`: slope, pitch tilt, formant, flute low weights) to recorded pipes. Needs
`pip install -r requirements-tools.txt` (optuna, matplotlib) and the native build.

Samples: `fit_samples/<type>/<NNN>-<note>.wav` (git-ignored, one recorded stop per type; any name
starting with the 3-digit MIDI note), 8' assumed, mixtures 2'. The loop region is the steady part
(without loop markers the envelope is used); a steady part shorter than 8 periods is rejected, a
measured pitch more than 30 cents off the name is warned about and used.

```
python -m tools.voice_fit measure --type all                  # harmonic CSV + PNG, energy above h32
python -m tools.voice_fit fit --type principal --trials 300 --jobs 4
python -m tools.voice_fit attack --type principal             # attack constants, steady part frozen
python -m tools.voice_fit report --type principal             # report.md, <type>.patch, A/B WAVs
python -m tools.voice_fit mixture                             # optional; needs fit_samples/mixture/ladder.txt
```

`fit` and `mixture` score **perceptually** by default (`--metric sc` is the older spectral-convergence fit described below): MFCC-RMSE plus ERB modulation depth (`voice_fit/features.py`, `distance.py`) on the full audio, rendered as the app plays it (detune, drift and harmonic jitter on), per register (the mean features of the notes within +-6 semitones of each `LEVEL_KNOTS` knot, the synth rendered at the same notes). Each distance is divided by the typical distance between neighbouring recordings retuned to the same pitch, so 1.0 means "as different as another pipe of the same stop". The study starts from the current voicing (first trial), tunes the spectrum constants, `noise_gain/_harmonic/_q`, `drift_cents/_amp`, `detune_cents`, `jitter_db` (a `TypeVoicing` field, default 0.8) and the six cutoff knots (never below twice the knot's fundamental), and penalises noise between harmonics more than 1 dB above the recordings', and a cutoff curve that bends by more than half an octave from knot to knot (0.1 per octave; a steady trend is free). The report lists current vs fitted for a second, never optimised distance (multi-scale STFT + modulation) and a guard: a recording must be closer to its own other half than to its static periodic copy. A voicing that does not win on both hold-out metrics is not applied (empty patch). Cost (2026-12-21, i7-9700KF, recordings of Hauptwerk stops): about 3-3.7 s per trial, 22 s to build the evaluator in each worker, `fit --type all --jobs 4 --trials 300` 60 min (a study stops after 100 trials without a 0.01 improvement; a window of 30 stopped studies that were still improving). Result on the five recorded stops (2026-12-22, every third note held out, held primary/secondary, current -> fitted, neighbour-distance units): principal 1.57/2.07 -> 1.45/1.91 and mixture 1.73/2.20 -> 1.53/2.16 (refit with the cutoff penalty) win on both metrics; flute (1.95/2.15 -> 2.42/2.37), reed (2.12/1.93 -> 2.10/2.23) and string (2.38/2.42 -> 2.38/2.25, primary a tie) keep the current voicing. The current flute, reed and string voicings are 6, 7 and 30 dB above the recordings' noise floor between harmonics, so the noise penalty dominates their objective and the study trades the primary metric for less noise. These principal and mixture patches are applied; without the penalty the principal reached 1.43/1.80, but its cutoff jumped between 1.8 and 15 kHz from register to register.

Evidence for the choice of metric: spec `docs/specs/2026-12-21-voice-fit-perceptual-design.md`.

Outputs go to `renders/fit/`. Nothing is written to `voicing.py`: apply the patch with
`git apply renders/fit/principal.patch` after listening to `principal-ab/A-current` against
`B-fitted`.

Metric: the spectral convergence `||ref - syn|| / ||ref||` of the time-averaged amplitudes of
harmonics 1..32 (+ 0.02 x LSD in dB) of the steady part, with a least-squares gain per note (the samples are normalised per note; shape
only; the recordings differ by several dB from note to note and the synth gives every note the
same power, so the report lists each note's level as a curve the synth still lacks). After the
smooth fit a per-harmonic correction table (`SpectrumParams.harmonic_db`, shared by all pitches)
is estimated from the median dB gaps and the fit is refined around it; it is kept only if the
hold-out SC drops. The report also gives the SC with one gain for the whole type. The smooth part of the per-note levels
becomes `SpectrumParams.level_curve_db` (dB at MIDI 36, 48, 60, 72, 84, 96, linear between, mean 0;
`level_curve_gain` scales each pipe's power in `pipe.py`); the report gives its RMS residual. Each candidate is rendered through the real core and engine with detune,
drift and harmonic jitter off and A4 set so the key sits at the sample's measured pitch. The
hold-out is whole octaves (MIDI 36-47 and 72-83). The study stops when the best value improved by
less than 0.01 over 30 trials; a `plateau` flag (hold-out SC above 0.35 or 0.15 above the training
SC) means the model cannot express the recording.

Limits (of the `sc` fit): the model is a smooth curve plus the shared table (a power-law slope, a tilt, one formant); pipe-to-pipe irregularities
(notches, a strong second harmonic) are outside it, so SC stays well above 0.01 on real samples.
The attack fit identifies the fundamental band's time constant; the upper bands are below the
noise. Mixture ranks must be on the engine ladder (`mixture.LADDER`, no 5th harmonic), and the engine plays consecutive ranks of it, so `ladder.txt` must list a consecutive run (for example 2, 1 1/3, 1, 2/3); `mixture` warns otherwise.

Mixture breaks: `python -m tools.voice_fit mixture-breaks` reads the notes x harmonics map of `fit_samples/mixture`, finds the notes where the rank set shifts (change-point detection, penalty from adjacent-note noise) and the ranks of each segment (NNLS over rank combs, as many ranks as `ladder.txt` lists), writes `renders/fit/mixture-breaks.json` and a patch for the `BREAKS` table in `sound/synth/mixture.py`. `BREAKS` is keyed by the stop's layout, `(index into LADDER of the lowest rank's footage, rank count)` (the command reads both from `ladder.txt`; `(3, 4)` = 2', 4 ranks), and the patch adds or replaces only that entry, so several recorded mixtures can coexist. `composition()` uses the entry of the stop's layout and the `MIX_TOP_HZ` formula for every other layout.

Irregularity listening test: `python -m tools.voice_fit irregularity --type string` writes `renders/fit/irregularity/<type>/` with `A-smooth` (shipped voicing), `B-oracle` (+ the measured per-note per-harmonic gaps) and `C-random` (same gaps shuffled between notes), plus `blind/` (files `NNN-x|y|z.wav`) and `blind-key.json` to check guesses afterwards.

## Fit

In synth mode a voice can be fitted to one library voice (`sound/fit/`). The fit is a dB value
per harmonic 1..32 at MIDI 36, 48, 60, 72, 84, 96 (limited to +-24), plus the Volume, Noise and
Attack sliders. It runs in its own process and reads the steady part of the recordings; the
reverb of a recording becomes part of the timbre, and release, chiff and the irregularity from
pipe to pipe are not fitted. A mixture keeps its Noise, because its ranks fall between the
key's harmonics. Noise and Attack often end at a slider limit: recordings carry more wind and
room than the synth's noise gives, and speak more slowly.

## Mixture ranks

The engine plays `mixture.sounding(note, ranks, repeats)`: a stop's ranks (hand set, or `default_ranks` from its name), each with its own type and footage, broken so that no pipe is higher than 2' on key c4. The `BREAKS` table and `MIX_TOP_HZ` described under voice fitting no longer change what is played.
