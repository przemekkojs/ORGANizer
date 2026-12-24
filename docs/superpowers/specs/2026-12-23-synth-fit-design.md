# Fit: match a synth voice to recorded pipes: design

## Intent

In synth mode a voice can be **fitted**. The user picks one voice from the voice
library and ORGANizer adjusts the synth voice so that its timbre is as close to
those recordings as the synthesizer allows. Which recordings to pick is the user's responsibility: fitting a flute to a trumpet
gives a poor result, and that is accepted.

## Goals

- One action per voice: choose a library voice, wait a short time, hear the result.
- A clearly closer timbre than the sliders alone can give, including the
  balance of individual harmonics along the keyboard.
- The sliders keep working on top of a fit.
- A fit can be removed, restoring the voice exactly as it was before.

## Non-goals

- A copy of the recording. Reverb, pipe-to-pipe irregularity and the attack
  transient are only approximated or ignored.
- Removing reverb from recordings.
- Any change to Sampler mode. The button exists only in synth mode.
- Changing the built-in voicing of a voice type (`sound/synth/voicing.py`);
  `tools/voice_fit` stays the developer tool for that.

## Anti-goals

- A fit that sounds worse than the voice did before and cannot be undone.
- The app process importing numpy, or the UI or audio stalling while fitting.

## Approaches

| | What | Trade-off |
|---|---|---|
| A | Optimise only the existing sliders | Transparent, but coarse: no slider sets individual harmonics |
| **B** | Sliders plus a per-voice spectrum correction | Much closer; the voice carries data that is not shown as sliders |
| C | B plus optimising the synth's internal constants | Most freedom; minutes per voice, extra libraries, doubtful gain |

**Chosen: B** (owner). How much closer B gets than A has not been measured.

## Behaviour

- A `Fit...` button inside the voice's edit dialog (opened by `Edit` on the
  voice row), only in synth mode and only for an existing voice. The Registers
  voice rows do not change. It is disabled while the dialog's voice type differs
  from the saved one.
- The Fit dialog lists the library voices (one can be chosen), and offers `Fit`,
  `Remove fit` (only when the voice has one), `Cancel`. An empty or missing
  library gives a message instead.
- While fitting: a progress indication and `Cancel`. The app stays usable and
  playable. A cancelled or failed fit changes nothing.
- On success the fit is applied at once, whether the edit dialog is later
  accepted or cancelled. Held notes of that voice restart, as
  they do today when pipes are rebuilt. A short report says which registers
  had recordings, which were filled from neighbours, and which harmonics hit
  the correction limit.
- The edit dialog and the Parameters dialog show that the voice is fitted.

## What a fit contains

1. **Spectrum correction**: dB per harmonic (1..32) at the keyboard knots
   `LEVEL_KNOTS` (MIDI 36, 48, 60, 72, 84, 96). The difference between the
   recording's steady-part harmonics and the synth's, median of the notes
   within 6 semitones of a knot, linear between knots, limited to +-24 dB.
   It also carries the loudness differences between registers. A harmonic the
   recording does not have above its noise floor is lowered to that floor.
2. **Sliders**, written as hand settings (so a name preset no longer affects
   them):
   - set to neutral, because the correction now carries the spectrum:
     Brightness, Aggression, Quint, Nasal, Bass-treble progression;
   - measured from the recording: Volume (to match the loudness the sampler
     would give the same recording), Noise, Attack time;
   - left alone: Width, Release time (the recorded release is mostly room),
     Detune, Mixture choruses.

## Parts

- **Analysis and fit** (`sound/fit/`, numpy, no Qt): reads the library voice
  through the same plan the sampler uses (all layers of a key summed as they
  would sound), skips generated (compass extension) pipes, analyses the steady
  loop part, compares with the synth model and returns a frozen result. The
  synth side can be computed from the pipe's known harmonic amplitudes; whether
  to render instead is left to the builder.
- **Worker process**: spawned on demand with a light target, like
  `voicelib.worker`; frozen picklable request, progress and reply messages; a
  Qt session object in `organizer/services`.
- **Synth**: `build_pipe_data` applies the correction for the pipe's note to
  its harmonic amplitudes. For a single-rank voice the index is the pipe's own
  harmonic number; for a mixture it is the harmonic of the key (rank x n),
  harmonics above 32 stay uncorrected. In single-rank voices, harmonics above 32
  (reeds) take the mean correction of the top eight. The pipe's level
  normalisation is computed from the uncorrected amplitudes, so the correction's
  loudness differences survive it. A change of correction rebuilds the voice's
  pipes. No Rust change.
- **Model and storage**: an optional field on `Voice` holding the correction,
  the slider values before the fit (for `Remove fit`) and the name of the
  library voice used. Saved only when set; `ProfileStore.VERSION` 8. It travels to
  the engine in `VoiceAdded` / `VoiceChanged`.
- **UI**: the button in the voice edit dialog (`voice_dialog.py`), a new Fit
  dialog in `ui/dialogs`.

## Rules for edge cases

- Changing the voice type removes the fit (the correction is relative to that
  type's model) and restores the earlier slider values. Renaming or changing
  footage keeps it.
- Fitting again replaces the fit; `Remove fit` still returns to the sliders
  from before the first one.
- Sliders moved after a fit are kept until `Remove fit`, which restores the
  earlier values.
- Keys are matched by MIDI note, harmonics by number, so recordings of another
  footage can be used.
- Library data is untrusted: paths are resolved through `Library.audio_path`
  and unreadable files are skipped and reported.
- No usable recording at all: the fit fails with a message.

## Success

- A test: a "recording" rendered by the synth with a known correction is fitted
  back to within 1 dB on the audible harmonics.
- On real library voices the harmonic distance per register is lower after the
  fit than before it.
- The owner's ear: fitted voice against the sample in Sampler mode.

## Left to the builder

Analysis windows and noise-floor estimate, how noise and attack are measured,
message and class names, dialog layout.
