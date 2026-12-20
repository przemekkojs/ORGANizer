# Synth voice fitter: design

Date: 2026-12-20. Follows plan 7b (voicing by ear). Status: reviewed (fresh reviewer, see "Review changes"), awaiting approval.

## Intent

Voicing by ear works but is slow: each hypothesis costs a listening round, and ~20 constants in `sound/synth/voicing.py` interact. The user has dry recordings of about 61 notes per stop type (principal, flute, string, reed, mixture). A tool should measure those recordings and fit the synthesizer's voicing constants to them, so the synth matches real pipes across the compass, and "bright by how much?" is answered by data.

## Goals

- Read a folder of real WAVs per stop type; report the measured harmonic envelope per note and how it changes with pitch.
- Fit the type's voicing constants (spectrum shape, pitch tilt, formants, chiff/noise levels, attack times) by minimising spectral convergence (SC) between real and synthetic sound, using Optuna.
- Validate on notes the fit never saw (hold-out), and report SC per note.
- Output a proposed patch to `voicing.py` (and render A/B WAVs) for the user to audition. The user still decides.
- Stay additive/wavetable. No neural network.

## Non-goals / anti-goals

- No auto-commit of fitted values; no recordings in the repo (`fit_samples/` git-ignored); no room modelling (samples are dry).
- No new synthesis structure (bands, envelopes, parameters). If the fit plateaus because the model cannot express something, the tool reports it as a follow-up rather than adding structure.
- Not a failure-to-ignore: a low SC that sounds worse than the by-ear voicing. The user's ear stays the final check.

## Constraints

- `tools/` only for the CLI and fit code (new package `tools/voice_fit/`); Qt-free; rendering through the real `SoundEngineCore`/`organ_engine`, as `tools/render_synth.py` does, so what is fitted is what is heard.
- Fit trials mutate global state (`voicing.VOICINGS` via `dataclasses.replace`, `voicing.PITCH_TILT_PER_OCTAVE`, and the copies of `HARMONIC_JITTER_DB`/`TARGET_RMS` imported into `pipe.py`), so Optuna runs trials in separate processes, never threads, and every trial builds a fresh engine and core (cached sources are keyed by voice id and note).
- `optuna` is a tools-only dependency (new `requirements-tools.txt`); the app and `sound/` never import it.
- Fitting renders with detune and drift set to 0, each note tuned to its measured f0 (A4 limited to 380-480 Hz), and the rendering sample rate equal to the WAV's. Noise and chiff are seeded from a hash of all static values, so their realisation changes with any parameter: the metric must not depend on it (see Design 3).
- `voicing.py` spectra are currently hard-coded lambdas. To be fittable they become small parametric functions whose defaults reproduce today's values exactly (a test pins that); this is the only change to `sound/`.

## Approaches considered

- **A. Fit each note independently**, then regress parameters on pitch. Matches each note best, but a note's fit is noisy and the pitch laws come out noisy (rejected as the main path).
- **B. One model per type, fitted across all octaves at once** on summed SC. Gives the pitch scaling for free and a directly usable patch; limited to what the model's shape can express.
- **C (chosen by the user): B plus a measurement stage first.** Extract per-note harmonic amplitudes, print/plot them against pitch, and use them to initialise B, so the optimiser starts near the answer. With ~61 notes per type there is enough data for a hold-out.

## Design

1. **Samples:** `fit_samples/<type>/<midi>.wav` (e.g. `reed/060.wav`), 8' assumed (mixtures 2', as `render_synth`) unless a footage suffix is given. The tool detects f0 and warns if it differs from the name by more than 30 cents.
2. **Measure (`measure`):** for each sample, take the steady part (after the attack, before the release; auto-detected from the envelope), estimate the amplitude of harmonics 1..32 and the noise floor. Output a CSV and plots: harmonic amplitude vs harmonic number per note, and vs pitch per harmonic.
3. **Fit (`fit`):** fit parameters per type (spectrum slope, tilt per octave, formant centre/width/gain where the type has one, plus the type's noise/chiff levels) with Optuna (TPE, seeded) on the sum of SC over the training notes: whole octaves (two or three kept out, the rest trained), because neighbouring semitones share fixed-Hz formants and mixture breaks, so alternate notes would only test interpolation. The plateau flag uses absolute hold-out SC. Metric: `SC = ||S_real - S_syn||_F / ||S_real||_F` on the time-averaged magnitude spectrum of the steady part (window long enough to resolve harmonics, about 4 sr / f0), which removes random start phases and the noise realisation. Because SC is dominated by the loud low harmonics, a log-weighted distance (LSD) is reported and added to the objective with a stated weight. Level: one gain per type is fitted, not per-note RMS matching (pipe.py normalises every pipe's power, so per-note matching would make `level` unidentifiable). Stop at SC improvement < 0.01 over a window of trials, or a trial cap.
4. **Attack pass:** after the steady fit, fit the attack constants (`tau_ms`, `overshoot`, `chiff_*`) on the first ~300 ms with the same metric, steady constants frozen.
5. **Report:** SC per note (train and hold-out), the fitted constants against current ones, and a plateau flag when the hold-out SC stays high (model shape not enough). Writes a patch file and A/B WAVs through the render tool.

## Review changes (fresh reviewer, 2026-12-20)

- The fit may also change what is not in `voicing.py` alone: the pitch tilt becomes per type, and attack/release pitch scaling (`pitch_scale`, `pipe.py:32`) and mixture constants (`mixture.py`) are fittable. So `sound/` changes are: `voicing.py`, `pipe.py` (tilt per type), `mixture.py` constants stay editable. The earlier "only voicing.py" claim is dropped.
- Spectra are named functions, not lambdas; the point stands.
- Reed formant (`voicing.py` `_reed`) and the string's 2-4 kHz boost (`_string`, a likely cause of the audible aliquots) are fitted parameters.
- Attack pass needs onset alignment (envelope cross-correlation) and compares envelope and band energies, not noise waveforms.

## Answers from the user (2026-12-20)

- Samples are Hauptwerk sample sets: whole WAVs with attack, loop region and release (the `voicelib` importer already reads them). The tool reads the loop region for the steady part and the first ~300 ms for the attack; no envelope-based steady-part detection is needed when loop markers exist (fallback to detection only for plain WAVs).
- One recorded stop per type sets the constants of every voice of that type; differences between voices come from scaling and the voice parameters later.
- The mixture is a baroque mixture of about six ranks, composition unknown (user guesses 3', 2', 1 3/5', 1 1/3', 1', 2/3'). The fit therefore treats a mixture recording as a sum of ranks of unknown pitch ratios: `measure` first finds the peak frequencies and reports the rank ratios it hears; the fit uses a user-confirmed ladder (a `mixture.toml`-style file in the sample folder, defaulting to the synth's own ladder) and does not fit breaks until ranks are confirmed. Mixture fitting is the last, optional stage.

## Left to the builder

Window sizes and STFT settings; the exact parameter lists per type and their bounds; the steady-part detection; Optuna trial counts; plot format; CLI flags.

## Open follow-ups (outside this design)

- Slow beating in mixtures: ranks are exact multiples of the key (`pipe.py:99-100`), so the beat the user hears comes from per-rank detune of up to 1.5 cents plus drift in `voicing.py` (and, between keys, the equal-tempered fifth). The by-ear `detune_cents`/`drift_cents` for mixtures is voicing and stays in plan 7b; the fitter does not model it.
- Energy above harmonic 32 (the synth's limit) is reported by `measure`, not fitted.
- "Air"/breath: if the fit shows the noise floor is under-modelled, a structural follow-up.
