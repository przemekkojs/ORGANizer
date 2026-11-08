# Sound engine prototype - design

Date: 2026-11-07. Status: draft for approval.

Naming: this document says **sound engine** for the new audio process. The
codebase already calls `MidiCommunicationDriver` "the engine"; that one is the
**MIDI engine** and is not touched by this design (except for one tap, below).

## Intent

ORGANizer today only controls an organ: Hauptwerk makes the sound. The owner
wants ORGANizer to make sound itself, synthesized (not sampled), in the spirit
of Organteq. This prototype proves the whole path: press a key, hear the right
pitch from every voice drawn on that keyboard. The sound is deliberately
crude; the structure (pipe models, voices, separate process, protocol) is what
matters, because better models (Waveguide, FEM/BEM, additive synthesis fed by
a separate parameter project the owner is developing) will be plugged in later.

Success = "just the sound plays": with the engine on, pressing keys on a
keyboard sounds every voice that is currently drawn, at the right pitch, with
sane polyphony, without freezing or slowing the UI or the MIDI path.

## Goals

- A pipe-model class hierarchy with a parameter dictionary per pipe.
- A `Voice` that derives all pipes of a rank from one base pipe.
- A mirror of every app voice inside the sound engine, kept in sync.
- Playback with polyphony management, in a separate process, with all hot
  numerics in a single Numba function over float32 numpy arrays.
- An "Engine" tab with settings; engine on by default; a startup progress
  dialog so slow initialization is not mistaken for a hung app.

## Non-goals (this prototype)

- Sampling, Waveguide, FEM/BEM, real additive models, the parameter-extraction
  system (separate project).
- Velocity sensitivity, tremulants, wind model, reverb/room, per-pipe voicing,
  per-voice volume, swell/expression pedals driving loudness, saving pipe
  parameters in profiles.
- Replacing Hauptwerk. It keeps working exactly as today.

## Anti-goals (failure even if it "works")

- Audio dropouts/clicks from normal playing (underruns, note on/off pops).
- The UI process, the MIDI input path or Hauptwerk latency getting slower
  because the sound engine exists or is busy.
- The app looking frozen while the engine starts.

## Constraints and decisions made by the owner

- Separate process. Numba for the numerics; **all numerical work in one
  function**; `np.ndarray` of `np.float32`.
- Five starter models: sine = flutes, saw = principals, triangle = strings,
  square = reeds, mixtures = a sum of waves (several sine partials). Cheap.
- Pitch is a plain MIDI-note-to-frequency mapping, scaled by the voice's
  **footage**: 8' sounds as written, 4' one octave up, 2' two octaves up,
  16' one octave down; fractional footage works (2 2/3' = a twelfth up).
  Formula: `f = 440 * 2**((note-69)/12) * 8 / footage`. Footage is already
  parsed to a `Fraction` by `voice_types.footage_value`.
- Engine tab settings: audio device, buffer size, sample rate, maximum
  polyphony. Engine is active by default; a checkbox disables it.
- A progress dialog while the engine initializes.
- Every voice created in the app (Registers tab) gets a mirror voice in the
  sound engine automatically (create, rename, change type/footage, delete).
- Open to a protocol other than MIDI between app and engine if MIDI is
  inefficient. Decision: it is (7-bit, no names/types), so use typed messages
  over a `multiprocessing` channel (below).

## Design

### Pipe model layer (Qt-free package, e.g. `sound/`)

- `VirtualPipe`: holds `params: dict`, a MIDI note and sample rate, and
  `make_sound(self) -> np.ndarray` returning float32 samples that the engine
  loops: exactly one period of the pipe's waveform (band-limited at
  construction time using the pipe's own frequency, so saw/square do not
  alias at high notes). The kernel plays the table at the right pitch with
  fractional phase and linear interpolation. This keeps the contract
  model-agnostic: a future Waveguide/FEM/additive model just returns a
  different loop buffer.
- Families: `FlueFlutePipe`, `FlueStringPipe`, `FluePrincipalPipe`,
  `ReedPipe` (strong/mellow variants later), `MixturePipe`. Prototype
  implementations: sine, triangle, saw, square, and summed sine partials
  (unison, octave, fifth; fixed decreasing amplitudes). Amplitudes are modest
  so a drawn stop is not painfully loud.
- `Voice` (sound-engine side, mirrors the app voice): `voice_id`, name, pipe
  type (from `VoiceType`), base pipe, footage, and `make_pipes()` creating the
  rest of the compass from the base pipe by the frequency formula above.
  Pipes are built lazily on first use and cached (256 voices x 128 notes of
  tables eagerly would be wasteful).
- A registry maps `VoiceType` -> pipe class, so adding a model is one line.
- Pipes whose fundamental is above what the sample rate can carry (e.g. 1/2'
  on high keys) are silent.

### Sound process

- Started with `multiprocessing` (spawn, Windows). It owns the audio stream
  (`sounddevice`, callback mode), the mirror voices, the active-note table and
  the polyphony manager. Audio never passes through the UI process.
- The audio callback drains pending control messages, then calls **one**
  Numba `@njit(cache=True, fastmath=True)` function that mixes all sounding
  pipes into the float32 output buffer: phase advance, table lookup with
  interpolation, attack/release ramps (short, to avoid clicks), gain, master
  volume and a soft limiter. Per-pipe state lives in preallocated float32/int
  arrays (phase, increment, gain, state, table offset), not Python objects.
- Polyphony: a "sounding pipe" is one (voice, note) pair; pressing one key
  with N voices drawn uses N. Limit is the Engine tab's maximum polyphony
  (default chosen by the builder, e.g. 256). At the limit, steal in this order:
  releasing pipes first, then the oldest. Stolen pipes ramp out quickly.
- The Numba kernel is compiled/cached on first start; this is the slow part
  that the progress dialog covers.

### Protocol (UI process <-> sound process)

Small picklable messages over a `multiprocessing` queue/pipe; the audio
callback never blocks on it.

- App -> engine:
  - registry: `voice_added/changed/removed` (voice_id, name, VoiceType,
    footage). Voice ID is the app's stable ID, so renames and reorders are
    safe.
  - state: **effectively drawn** per voice (`Voice.is_enabled`: global per
    voice, already including Crescendo, Generals and cancelers) plus each
    keyboard's `voice_ids` membership (a voice may belong to several
    keyboards). A voice sounds for a key iff it is in that keyboard's
    `voice_ids` and drawn. Sent when the *applied* state changes, not when it
    is merely requested (rollbacks therefore arrive as corrections). Builder
    finds the single observation point in `OrganService`/`apply_midi_change`.
  - notes: `note_on/note_off` per keyboard (see "Where notes come from").
  - settings: audio device, buffer, sample rate, max polyphony, master
    volume; and `shutdown`.
- Engine -> app: startup stage/progress events (process started, compiling
  kernel, opening audio, ready), errors (no audio device, crash), and
  optionally a polyphony/underrun counter for the Engine tab.

### Where notes come from

The MIDI driver already turns a physical key press into virtual messages on
the logical channel of the target keyboard, **after** channel couplers
(directional, held-note counted) are applied. A keyboard's `OrganKeyboard.channel`
is that logical channel and `keyboard.voice_ids` lists its voices. So the
sound engine taps the driver's virtual outgoing note messages: channel ->
keyboard -> voices drawn there -> pipes. Couplers therefore need no
re-implementation. The tap must run before the virtual port is written, so it
works even when loopMIDI is absent, and it must be non-blocking (a put on the
queue). Notes also continue to go to Hauptwerk unchanged.

Tap details (answered from the code): `MidiCommunicationDriver._send_virtual_message`
returns early when the virtual output is unavailable, and it also carries
control traffic (voices 14/15, couplers 12, rollbacks, feedback). So the tap
goes at the top of that method (before the availability check) - or better,
at the single place where `couple_message` results are produced - and
forwards **only** Note On/Off whose channel is a keyboard channel
(`DEVICE_LOGICAL_CHANNELS`, i.e. 1-11 and 16; 12-15 are never keyboards).
Keyboard channels are unique per keyboard, and `OrganKeyboard.channel` can be
changed at runtime, so the service resolves channel -> keyboard from the
current state on every event (or is told on change). A Note On with velocity
0 is a Note Off. (Decision for
approval: sound engine and Hauptwerk play **together**; the checkbox is how
you silence the engine.)

### UI and lifecycle

- New "Engine" tab: enable checkbox (on by default), audio device, buffer
  size, sample rate, max polyphony, master volume, status line (stopped /
  starting / running / error) and, optionally, live pipe count.
- Progress dialog (frameless `BaseDialog` family per the codebase rule: no
  `QMessageBox`) shown while the engine starts, with the stage text; closes on
  ready; on failure shows the error and the app continues without sound.
- Starting/stopping the process, applying settings changes (restart of the
  audio stream as needed) and re-sending the full registry/state after a
  restart or profile load are the service's job.
- Settings are persisted app-wide (not per profile) in a small JSON beside
  `midi-backend.json`.

### Code placement (fits existing patterns)

- Qt-free `sound/` package at top level next to `midi/` (pipes, voice,
  kernel, process entry point, protocol messages). One-way dependency: the app
  depends on `sound`, never the reverse.
- `organizer/services/sound_service.py` (Qt facade, owns the process and
  channel, observes organ state) with components in
  `organizer/services/sound_components/` if it grows; `ui/panels/engine_panel.py`
  as a `MainWindow` mixin and `ui/dialogs/` for the progress dialog, following
  the facade + mixin conventions in `CLAUDE.md`. The render-scope table
  (`Panel`) gets an `ENGINE` entry.
- `requirements.txt`: add `numpy`, `numba`, `sounddevice`.
- Tests with fakes: no audio hardware and no real second process needed. The
  kernel is testable by calling it directly on buffers (frequency via FFT,
  float32 dtype, finite values, no clipping, footage-to-pitch table, stealing
  rules); protocol and service logic are testable with an in-process fake
  channel and a fake audio backend.

## Live changes while keys are held (my call, like a real organ)

The engine keeps a held-key table per keyboard. Drawing a voice while a key
is held starts that voice's pipe for the held key; undrawing it releases that
pipe with the normal release ramp (no click). Releasing the key releases all
its pipes. A coupler appearing/disappearing is just more/fewer Note On/Off on
the target channel from the driver, so it needs nothing special. Changing a
keyboard's channel or voice list mid-play releases its sounding pipes.

## Other small calls

- Fixed A=440, equal temperament, no tuning/transposition setting.
- Missing or invalid footage plays as 8'.
- `spawn` needs an importable, `__main__`-guarded entry; the builder makes the
  sound process entry a module-level function. Numba cache goes under
  `~/.organizer/` (user-writable). Running from source only; no packaging.

## Left to the builder

- Table length, interpolation details, envelope times, default polyphony and
  buffer sizes, number/amplitude of mixture partials, loudness scaling for many
  simultaneous pipes, and soft-limiter shape.
- Exact transport (Queue vs Pipe vs shared memory for note events), and how to
  observe applied-state changes in `OrganService` with minimal coupling.
- Pipe cache size/eviction. How to keep per-pipe tables addressable from the
  one Numba function (e.g. a pooled float32 array plus offsets).
- Whether a voice with no footage plays as 8' (assumed here: yes).

## Calls I made (not decided by the owner)

- Package name `sound/` and the term "sound engine".
- Sound engine and Hauptwerk play together by default.
- Voice with no footage = 8'.
- Pipes are per-note one-period loop tables played by the kernel, not
  per-sample synthesis inside the model; model code runs only when a pipe is
  built.
- Settings stored app-wide in a JSON file beside `midi-backend.json`.
- Mixture = unison + octave + fifth sine partials; everything else as owner
  listed.
