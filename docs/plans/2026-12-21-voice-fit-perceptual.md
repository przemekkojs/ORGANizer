# Voice fit with a perceptual metric (stage 1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `python -m tools.voice_fit fit` optimises MFCC-RMSE + ERB modulation on full audio rendered the way the app plays it, tunes noise, drift, detune, jitter and the low-pass curve, and reports guards; engine sound is unchanged.

**Architecture:** A new feature/distance layer (`features.py`, `distance.py`) feeds a `PerceptualEvaluator` (`perceptual.py`) that scores a candidate `TypeVoicing` per register (mean features of notes within +-6 semitones of each `LEVEL_KNOTS` knot, synth rendered at the same notes). `fit.py` gets a second study kind and `fit_perceptual`; the old SC path stays behind `--metric sc` (my call: keeps the existing tests and `attack`/`mixture-breaks` untouched). Jitter becomes a per-type `TypeVoicing` field.

**Tech Stack:** Python 3.11+, numpy, scipy, librosa (new, tools only), optuna, pytest; native `organ_engine` build for render tests.

**Spec:** `docs/specs/2026-12-21-voice-fit-perceptual-design.md`

## Global Constraints

- Features: MFCC 1..13 (20 computed, librosa defaults), time mean; 32 ERB gammatone bands 60 Hz..14 kHz applied in the frequency domain; Hilbert envelope at 2 kHz; modulation depth (RMS / mean, clipped at 1.5) in octave bands 2..500 Hz; band weight = mean envelope ** 0.6; signal level-normalised to RMS 0.1, at most 1.5 s.
- Targets: per knot of `LEVEL_KNOTS`, mean features of recordings within +-6 semitones; synth rendered at the same notes; a knot needs at least 2 notes.
- Distance: `mfcc / s_mfcc + mod / s_mod` (primary); the scales are the median distance between neighbouring recordings retuned to the same pitch. Second metric (never optimised): multi-scale STFT (256/1024/4096) + modulation, scaled the same way.
- Render what the app plays: detune, drift, jitter on (`clean=False`).
- Noise ceiling: penalise a candidate whose inter-harmonic floor exceeds the recording's by more than 1 dB.
- Cutoff knot lower bound is twice the knot's fundamental. Hold-out octaves stay MIDI 36-47 and 72-83. Nothing is written to `voicing.py`; output stays a patch.
- A type that does not beat the current voicing on hold-out in both metrics keeps it (the report says so).
- `attack`, `mixture-breaks`, the sampler, reverb and the app are not touched. Work on a branch, not `main`.

## Review Focus

- Bass notes (C2, 65 Hz; mixture rank at 1 kHz) give finite features and distances (the IIR gammatone blew up there).
- Short steady parts (mixture, ~0.5 s per half) and 44.1 kHz recordings: bands above 0.45 x rate must be dropped, not crash or poison the distance.
- A silent or inaudible render (no audible pipe) scores as a large finite penalty, never NaN or an exception.
- A register with fewer than 2 notes in its window is skipped; a type with no usable knot raises a clear `ValueError`.
- `jobs > 1`: the evaluator is built inside each spawned worker (nothing unpicklable crosses the pipe), and the same seed gives the same best parameters.
- Default `jitter_db` leaves every existing rendered pipe bit-identical.

---

### Task 1: Features

**Files:**
- Create: `tools/voice_fit/features.py`, `tests/tools/test_voice_fit_features.py`
- Modify: `requirements-tools.txt` (add `librosa`)

**Interfaces:**
- Produces: `Features` (frozen dataclass: `mfcc: np.ndarray` shape (13,), `mod: np.ndarray` shape (32, 8), `weights: np.ndarray` shape (32,), `stft: tuple[np.ndarray, np.ndarray, np.ndarray]` mean magnitude spectra for FFT sizes 256/1024/4096), `extract(x: np.ndarray, rate: int) -> Features`, `average(items: Sequence[Features]) -> Features`, `interharmonic_db(x: np.ndarray, rate: int, f0: float) -> float` (power at (k+0.5)*f0, k=1..16, median, in dB relative to the mean power at k*f0; -120 when silent).

- [ ] **Step 1: `git switch -c feature/voice-fit-perceptual`; write the failing tests** in `tests/tools/test_voice_fit_features.py`: `test_gain_invariant` (`extract(x)` equals `extract(3*x)`, `np.allclose`); `test_bass_is_finite` (a 65.4 Hz sawtooth of 1.5 s at 48000 and at 44100: every array finite); `test_tremolo_raises_modulation` (a 262 Hz harmonic tone vs the same with 5 Hz 30 % amplitude modulation: `extract(am).mod` sum is larger by at least 2x in the band 4..8 Hz, column index 1); `test_bands_above_nyquist_have_zero_weight` (rate 22050: `weights[-1] == 0` and `mod[-1]` all zero); `test_average_of_one_is_identity`; `test_interharmonic_noise_rises` (pure harmonic tone -> below -50 dB; the same plus white noise at -30 dB -> above -35 dB).
- [ ] **Step 2: Run** `python -m pytest tests/tools/test_voice_fit_features.py -q` -> FAIL (module missing).
- [ ] **Step 3: Implement** `features.py`. ERB centre frequencies as in `ERB_LOW_HZ..ERB_HIGH_HZ` on the Glasberg-Moore scale; per band multiply the analytic-signal spectrum by `(1 + 1j*(f-fc)/(1.019*24.7*(1+0.00437*fc)))**-4`, inverse FFT, abs, resample to 2 kHz with `scipy.signal.resample_poly` after dropping the first 50 ms; modulation power via a Hann-windowed 8192-point FFT. Weights normalised to sum 1 (all zero bands stay zero). `librosa.feature.mfcc(n_mfcc=20)[1:14].mean(axis=1)`.
- [ ] **Step 4: Run** the tests -> PASS.
- [ ] **Step 5: Commit** `feat(voice_fit): perceptual features (MFCC, ERB modulation, multi-scale STFT)`.

### Task 2: Distances and scales

**Files:**
- Create: `tools/voice_fit/distance.py`, `tests/tools/test_voice_fit_distance.py`

**Interfaces:**
- Consumes: `Features`, `extract` (Task 1); `Sample`, `analysis_f0` (`samples.py`, `render.py`).
- Produces: `Scales` (frozen: `mfcc`, `mod`, `multi`: float); `mfcc_rmse(a, b) -> float`; `modulation_distance(a, b) -> float` (RMS over bands and modulation bins of the difference, weighted by the mean of the two weight vectors); `multiscale_distance(a, b) -> float` (per FFT size: relative L2 after a least-squares gain plus mean absolute log difference with floor 1e-4 of the peak; summed); `primary(a, b, s: Scales) -> float`; `secondary(a, b, s: Scales) -> float`; `neighbour_scales(samples: Sequence[Sample], limit: int = 12) -> Scales` (median of the raw distances between adjacent notes, the neighbour resampled by `scipy.signal.resample_poly` to the reference's pitch, features from the steady part cut to the shorter half; adjacent pairs spread evenly when more than `limit`; `ValueError` when no pair exists).

- [ ] **Step 1: Write the failing tests:** identical features give 0 for all three distances; `test_dead_copy_is_farther_than_second_half` (a noisy harmonic tone `x`; the static copy built from `avg_spectrum` of its first half; `primary(f(x[:n]), f(x[n:]), s) < primary(f(x[:n]), f(static), s)` with `s = Scales(1,1,1)`); `test_neighbour_scales_positive` on three synthetic `Sample`s built like `test_voice_fit_fit.py` does (semitone-spaced noisy tones); `test_neighbour_scales_needs_a_pair` (one sample -> `ValueError`).
- [ ] **Step 2: Run** -> FAIL.
- [ ] **Step 3: Implement** the functions in `distance.py` with the signatures above.
- [ ] **Step 4: Run** -> PASS.
- [ ] **Step 5: Commit** `feat(voice_fit): perceptual distances and neighbour scales`.

### Task 3: Jitter becomes a per-type field

**Files:**
- Modify: `sound/synth/voicing.py` (`TypeVoicing`), `sound/synth/pipe.py:13,45`, `tools/voice_fit/render.py:22-33`, `tools/voice_fit/irregularity.py:65-71`, `tests/tools/test_voice_fit_render.py:44-53`
- Test: `tests/sound/test_voicing_params.py` (or the nearest existing voicing test)

**Interfaces:**
- Produces: `TypeVoicing.jitter_db: float = HARMONIC_JITTER_DB` (last field with a default, before `spectrum`; the five `VOICINGS` entries stay positional and unchanged); `build_pipe_data` reads `v.jitter_db`; `render.installed(..., clean=True)` sets `jitter_db=0.0` on the candidate instead of patching `pipe.HARMONIC_JITTER_DB`; `render_window(..., clean: bool = True)` and `render_note(..., clean: bool = True)` pass `clean` to `installed`.

- [ ] **Step 1: Write the failing tests:** `test_default_jitter_db` (every `VOICINGS[t].jitter_db == 0.8`); `test_default_jitter_pipe_unchanged` (build the same pipe through `build_pipe_data` before/after is covered by the existing fixtures: run the existing sound tests, no new fixture); `test_jitter_zero_changes_tables` (a `dataclasses.replace(principal, jitter_db=0.0)` installed gives different `SynthData.tables` than the default); update `test_context_restores_state` to assert `voicing.VOICINGS["principal"].jitter_db == 0.0` inside the context; `test_render_unclean_keeps_drift` (`render_note(s, v, 1.0, clean=False)` differs from the clean render and is equal on a second call).
- [ ] **Step 2: Run** `python -m pytest tests/tools/test_voice_fit_render.py tests/sound -q -m "not slow"` -> new tests FAIL.
- [ ] **Step 3: Implement** the field, switch `pipe.py` and `irregularity.py` to it, remove the module-global patching in `render.py`.
- [ ] **Step 4: Run** the same command -> PASS (existing sound tests prove the default is bit-identical).
- [ ] **Step 5: Commit** `refactor(sound): harmonic jitter is a per-type voicing field`.

### Task 4: Patch writes the new fields

**Files:**
- Modify: `tools/voice_fit/report.py` (`_POSITION`, `patched_source`, `_field_source`)
- Test: `tests/tools/test_voice_fit_report.py`

**Interfaces:**
- Produces: `patched_source(src, voice_type, best, attack=None, level=None, noise: bool = False)`; with `noise=True` it also writes `noise_gain` (pos 11), `noise_harmonic` (12), `noise_q` (13), `detune_cents` (15), `drift_rate_hz` (16), `drift_cents` (17), `drift_amp` (18) in place, and `jitter_db` as a trailing keyword argument (replaced when present, appended before the closing parenthesis when absent).

- [ ] **Step 1: Write the failing tests:** `test_noise_fields_round_trip` (fit-style `best` with changed values -> `patched_source(..., noise=True)` -> `ast` parse -> evaluate the `VOICINGS` entry, assert each field equals `best`'s to 4 significant digits); `test_jitter_keyword_added_then_replaced` (apply twice, exactly one `jitter_db=` in the entry); `test_default_call_unchanged` (`noise=False` leaves the source byte-identical to today's output).
- [ ] **Step 2: Run** -> FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `python -m pytest tests/tools/test_voice_fit_report.py -q` -> PASS.
- [ ] **Step 5: Commit** `feat(voice_fit): patch can write noise, drift, detune and jitter`.

### Task 5: Perceptual evaluator

**Files:**
- Create: `tools/voice_fit/perceptual.py`, `tests/tools/test_voice_fit_perceptual.py`

**Interfaces:**
- Consumes: Tasks 1-3; `discover`, `load_sample`, `split_octaves`, `HOLDOUT`; `steady_signal`; `render_note`, `a4_for`, `analysis_f0`, `mixture_installed`; `LEVEL_KNOTS`.
- Produces: constants `HOLD_S = 2.0`, `REF_S = 1.5`, `WINDOW = 6`, `NOISE_TOLERANCE_DB = 1.0`, `NOISE_PENALTY = 0.5` (per dB, in score units), `SILENT_PENALTY = 10.0`; `class PerceptualEvaluator(root: Path, voice_type: str, holdout=HOLDOUT, step: int = 3)` with attributes `train`, `held`, `scales: Scales`, `mix_layout`, `mix: tuple[float, float] | None = None`, and methods `knots(split: str) -> dict[int, list[Sample]]` (knot -> notes within +-6, only knots with >= 2 notes, split is `"train"` or `"held"`), `score(candidate: TypeVoicing, split: str = "train", metric: str = "primary") -> float` (mean over knots of the distance between the mean recording features and the mean synth features; synth rendered with `clean=False` for every `step`-th note of the window but at least 2; an inaudible render adds `SILENT_PENALTY` for that knot), `noise_excess_db(candidate, split="train") -> float` (largest per-knot excess of the synth's `interharmonic_db` over the recording's, floored at 0), `objective(candidate) -> float` (`score` + `NOISE_PENALTY * max(0, excess - NOISE_TOLERANCE_DB)`). `ValueError` when no knot qualifies.

- [ ] **Step 1: Write the failing tests** with a tmp folder of synthetic noisy recordings made by rendering a known voicing (reuse `write_note`/`f0_of` helpers from `test_voice_fit_fit.py` by copying them): `test_known_voicing_scores_better_than_wrong` (truth slope 1.2 vs slope 3.0: `score(truth) < score(wrong)`); `test_knots_need_two_notes` (a folder with one note raises `ValueError`); `test_silent_candidate_is_finite` (candidate with `level=0.0`: result finite and >= `SILENT_PENALTY`); `test_noise_excess_flags_extra_noise` (candidate with `noise_gain` x20 has excess > 3 dB, the truth has <= 1 dB); `test_held_split_uses_held_notes` (`knots("held")` windows contain only notes in `HOLDOUT`).
- [ ] **Step 2: Run** `python -m pytest tests/tools/test_voice_fit_perceptual.py -q` -> FAIL.
- [ ] **Step 3: Implement** per the interface; recording features are computed once in `__init__` per note (extract from `steady_signal(s)[:REF_S*rate]`), averaged per knot at call time; `mix` handled with `mixture_installed(*self.mix)` like `Evaluator.synth`.
- [ ] **Step 4: Run** -> PASS.
- [ ] **Step 5: Commit** `feat(voice_fit): perceptual evaluator with per-register targets`.

### Task 6: Search space

**Files:**
- Modify: `tools/voice_fit/space.py`
- Test: `tests/tools/test_voice_fit_space.py` (create)

**Interfaces:**
- Produces: `suggest_perceptual(trial, voice_type: str, base: TypeVoicing) -> TypeVoicing`: the spectrum constants of `suggest(...)` plus `noise_gain` (x0.1..x4, log), `noise_q` (x0.5..x2), `noise_harmonic` (x0.5..x2), `drift_cents` (0..2.0), `drift_amp` (0..0.06), `detune_cents` (0..3.0), `jitter_db` (0..2.0) and `params.cutoff_curve_hz`: six knots, each log-uniform from `2 * f0(LEVEL_KNOTS[i])` to 16000 Hz (>= 16000 means no filtering at that knot). `NO_CUTOFF_HZ = 16000.0`.

- [ ] **Step 1: Write the failing tests** with `optuna.trial.FixedTrial`/a real study of 5 trials: `test_every_knot_cutoff_stays_above_twice_f0` (no returned knot below `2*f0` of MIDI 36: 130.8 Hz), `test_all_new_fields_in_range`, `test_mixture_and_string_use_the_same_space` (both return a `TypeVoicing` with 6 cutoff knots).
- [ ] **Step 2: Run** -> FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** -> PASS.
- [ ] **Step 5: Commit** `feat(voice_fit): search space for noise, drift, detune, jitter and cutoff`.

### Task 7: `fit_perceptual`, guards and result

**Files:**
- Modify: `tools/voice_fit/fit.py` (`_worker`, `_run_study`, new `fit_perceptual`), `tools/voice_fit/report.py` (`save_result`/`load_result`)
- Create: `tools/voice_fit/guards.py`
- Test: `tests/tools/test_voice_fit_perceptual_fit.py` (create; `slow` where it spawns processes)

**Interfaces:**
- Consumes: Tasks 1-6; `Evaluator.table_update`, `Evaluator.final`, `Evaluator.level_curve` (old evaluator, built on the same root only for the table and level curve).
- Produces: `guards.static_copy(x: np.ndarray, rate: int, f0: float) -> np.ndarray` (sum of sines at the recording's own `avg_spectrum` amplitudes, fixed random phases); `guards.static_check(evaluator: PerceptualEvaluator) -> tuple[float, float]` (primary distance of a recording's first half to its own second half, and to its static copy, medians over the training notes); `PerceptualSummary` dataclass (`current` and `fitted`: `dict[str, dict[str, float]]` keyed `"train"`/`"held"`, each with `"primary"` and `"secondary"`; `real_vs_real: float`, `real_vs_static: float`, `noise_excess_db: float`, `wins: bool`) and `FitResult.perceptual: PerceptualSummary | None = None`; `fit_perceptual(samples_root: Path, voice_type: str, trials: int, jobs: int, out: Path, seed: int = 1, table: bool = True) -> FitResult` (study kind `"perceptual"` minimising `objective` with `suggest_perceptual`; after it the table is kept only if the held primary score drops, the level curve is set as in `fit_type`; `wins` is true when held primary and held secondary are both lower than the current voicing's; when false `best` is the current voicing so the patch is a no-op). `save_result`/`load_result` round-trip `perceptual` (key absent in old files -> `None`). The evaluator is created inside `_worker`.

- [ ] **Step 1: Write the failing tests:** `test_static_copy_is_periodic_and_quiet_between_harmonics` (`interharmonic_db` of the copy < -50 dB); `test_static_check_prefers_real` (`real_vs_real < real_vs_static` on noisy synthetic recordings); `test_fit_perceptual_improves_on_wrong_start` (recordings from a truth with noise and slope 1.2; `PRISTINE` start; 12 trials, 1 job: fitted held primary < current held primary, `result.perceptual.wins`); `test_not_winning_keeps_current` (0 trials budget stub: `fit_perceptual` with `trials=1` on pure-noise recordings -> if `wins` is false then `best.params == VOICINGS[t].params`); `test_seed_reproducible` (two runs, same seed, `best.params` equal); `test_result_json_round_trip_with_perceptual`; `test_old_result_file_loads` (a JSON without `"perceptual"`); `@slow test_two_jobs_run` (`jobs=2`, 4 trials).
- [ ] **Step 2: Run** `python -m pytest tests/tools/test_voice_fit_perceptual_fit.py -q` -> FAIL.
- [ ] **Step 3: Implement.** `_worker` gets `kind == "perceptual"` (and `"perceptual-mixture"` for Task 8): builds `PerceptualEvaluator`, trial value = `objective(suggest_perceptual(trial, voice_type, base))`; `EarlyStop` as for `steady`.
- [ ] **Step 4: Run** -> PASS (the slow test with `-m slow`).
- [ ] **Step 5: Commit** `feat(voice_fit): perceptual fit with guards`.

### Task 8: Mixture stage on the new evaluator

**Files:**
- Modify: `tools/voice_fit/mixture_fit.py`, `tools/voice_fit/fit.py` (`"perceptual-mixture"` branch)
- Test: `tests/tools/test_voice_fit_mixture.py`

**Interfaces:**
- Produces: `fit_mixture(samples_root, trials, jobs, out, seed=1, metric: str = "perceptual") -> MixtureFit`; with `"perceptual"` the study draws `mix_top_hz` (2500..10000) and `rank_fall_db` (0..3) and the candidate from `suggest_perceptual`, scoring with `PerceptualEvaluator(..., ).mix = (top, fall)`; the result carries `perceptual` like Task 7; `"sc"` is today's behaviour; the `ladder.txt` checks and warnings are unchanged.

- [ ] **Step 1: Write the failing tests:** extend the existing mixture tests with `test_perceptual_mixture_returns_mix_constants` (synthetic mixture folder with `ladder.txt`; `0 < fit.rank_fall_db <= 3`, `fit.result.perceptual is not None`) and `test_sc_metric_still_works`.
- [ ] **Step 2: Run** `python -m pytest tests/tools/test_voice_fit_mixture.py -q` -> FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** -> PASS.
- [ ] **Step 5: Commit** `feat(voice_fit): mixture stage scored perceptually`.

### Task 9: CLI, report and docs

**Files:**
- Modify: `tools/voice_fit/__main__.py`, `tools/voice_fit/report.py` (`write_report`, `write_patch`), `sound/README.md` ("Voice fitting"), `CLAUDE.md` (the `voice_fit` command line comment), `tests/tools` (CLI/report tests)

**Interfaces:**
- Produces: `fit --metric {perceptual,sc}` (default `perceptual`) and the same flag on `mixture`; `write_report` adds, when `result.perceptual` is set, a table current vs fitted for train/held x primary/secondary, `real_vs_real` vs `real_vs_static`, the noise excess and a line `Keeps the current voicing: it does not win on both hold-out metrics.` when `wins` is false; `write_patch` passes `noise=True` for perceptual results.

- [ ] **Step 1: Write the failing tests:** `test_report_has_perceptual_table` (a `FitResult` with a `PerceptualSummary`: the markdown contains `primary`, `secondary`, `static`); `test_report_says_current_kept_when_not_winning`; `test_patch_contains_noise_fields_for_perceptual` (`drift_cents`, `jitter_db` in the diff); `test_parser_default_metric` (`build_parser().parse_args(["fit","--type","string"]).metric == "perceptual"`).
- [ ] **Step 2: Run** `python -m pytest tests/tools -q -m "not slow"` -> new tests FAIL.
- [ ] **Step 3: Implement**, then update the README paragraph (metric, targets, guards, `--metric sc` as the old behaviour, the limits listed in the spec) and the CLAUDE.md command comment.
- [ ] **Step 4: Run** `python -m pytest tests/tools tests/sound -q -m "not slow"` -> PASS.
- [ ] **Step 5: Commit** `feat(voice_fit): --metric flag, perceptual report and docs`.

### Task 10: Measure the cost, run the five types

**Files:**
- Modify: `sound/README.md` (a measured line), possibly `tools/voice_fit/__main__.py` (default `--trials`)

- [ ] **Step 1: Time one trial** on the real recordings: `python -c "import time; from pathlib import Path; from tools.voice_fit.perceptual import PerceptualEvaluator; from sound.synth.voicing import VOICINGS; e=PerceptualEvaluator(Path(r'D:\Programming\Repos\ORGANizer-plan-7b\fit_samples'),'string'); t=time.time(); e.objective(VOICINGS['string']); print(time.time()-t)"`. Choose the default `--trials` so one type finishes in about 30 minutes at `--jobs 4`; record seconds per trial in `sound/README.md`.
- [ ] **Step 2: Fit all types:** `python -m tools.voice_fit fit --type all --samples D:\Programming\Repos\ORGANizer-plan-7b\fit_samples --jobs 4`, then `python -m tools.voice_fit report --type all --samples D:\Programming\Repos\ORGANizer-plan-7b\fit_samples`. Expected: five `renders/fit/<type>-report.md` files; per type the report states win or keeps-current.
- [ ] **Step 3: Summarise** current vs fitted held-out scores, guards and noise excess per type for the user. Apply no patch; the user decides after reading it.
- [ ] **Step 4: Commit** `docs(sound): measured cost of a perceptual fit trial`.
