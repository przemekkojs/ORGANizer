# Synth voice fitter: design

Date: 2026-12-20. Follows plan 7b (voicing by ear). Status: awaiting approval.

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
- `optuna` is a tools-only dependency (new `requirements-tools.txt`); the app and `sound/` never import it.
- Deterministic rendering for fitting (fixed voice id and seed), so SC differences come from parameters only.
- `voicing.py` spectra are currently hard-coded lambdas. To be fittable they become small parametric functions whose defaults reproduce today's values exactly (a test pins that); this is the only change to `sound/`.

## Approaches considered

- **A. Fit each note independently**, then regress parameters on pitch. Matches each note best, but a note's fit is noisy and the pitch laws come out noisy (rejected as the main path).
- **B. One model per type, fitted across all octaves at once** on summed SC. Gives the pitch scaling for free and a directly usable patch; limited to what the model's shape can express.
- **C (chosen by the user): B plus a measurement stage first.** Extract per-note harmonic amplitudes, print/plot them against pitch, and use them to initialise B, so the optimiser starts near the answer. With ~61 notes per type there is enough data for a hold-out.

## Design

1. **Samples:** `fit_samples/<type>/<midi>.wav` (e.g. `reed/060.wav`), 8' assumed unless a footage suffix is given. The tool detects f0 and warns if it differs from the name by more than 30 cents.
2. **Measure (`measure`):** for each sample, take the steady part (after the attack, before the release; auto-detected from the envelope), estimate the amplitude of harmonics 1..32 and the noise floor. Output a CSV and plots: harmonic amplitude vs harmonic number per note, and vs pitch per harmonic.
3. **Fit (`fit`):** fit parameters per type (spectrum slope, tilt per octave, formant centre/width/gain where the type has one, plus the type's noise/chiff levels) with Optuna (TPE, seeded) on the sum of SC over the training notes: every other note, with the rest held out. Metric: `SC = ||S_real - S_syn||_F / ||S_real||_F` on magnitude STFTs, after RMS level matching, steady part only. Stop at SC improvement < 0.01 over a window of trials, or a trial cap.
4. **Attack pass:** after the steady fit, fit the attack constants (`tau_ms`, `overshoot`, `chiff_*`) on the first ~300 ms with the same metric, steady constants frozen.
5. **Report:** SC per note (train and hold-out), the fitted constants against current ones, and a plateau flag when the hold-out SC stays high (model shape not enough). Writes a patch file and A/B WAVs through the render tool.

## Left to the builder

Window sizes and STFT settings; the exact parameter lists per type and their bounds; the steady-part detection; Optuna trial counts; plot format; CLI flags.

## Open follow-ups (outside this design)

- Pure/well-tempered fifths for mixtures: a temperament table question, not voicing.
- "Air"/breath: if the fit shows the noise floor is under-modelled, a structural follow-up.
