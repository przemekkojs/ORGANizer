# Synth Voice Fitter Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A tool that measures real Hauptwerk pipe samples and fits the synthesizer's per-type voicing constants to them with Optuna, minimising spectral convergence.

**Architecture:** `tools/voice_fit/` (Qt-free CLI package) reads sample WAVs through `voicelib.wav`, measures harmonic envelopes, renders the same notes through the real `SoundEngineCore`/`organ_engine` (as `tools/render_synth.py` does) with candidate voicing constants, and scores time-averaged magnitude spectra. The only change in `sound/` is making the per-type spectrum parametric (defaults = today's sound) and the pitch tilt per type.

**Tech Stack:** Python 3.11+, numpy, optuna, matplotlib (tools only, `requirements-tools.txt`), `voicelib.wav`, `organ_engine`.

**Spec:** `docs/superpowers/specs/2026-12-20-synth-voice-fitter-design.md`

**Branch:** `engine/plan-7c` created from `engine/plan-7b` (it holds the committed voicing rounds 1-2). Process: `docs/superpowers/plans/2026-12-15-engine-process.md`.

## Global Constraints

- Samples live in `fit_samples/<type>/<midi>.wav` (3 digits, e.g. `reed/060.wav`), git-ignored; 8' assumed, mixtures 2'. No recording ever enters the repo. Renders go to git-ignored `renders/`.
- `optuna`/`matplotlib` only in `requirements-tools.txt`; `sound/`, `midi/`, `organizer/`, `voicelib/` never import them. `tools/voice_fit` may import `sound` and `voicelib`.
- Changes under `sound/` are limited to `sound/synth/voicing.py`, `sound/synth/pipe.py` (per-type tilt) and `sound/synth/mixture.py` constants. `python -m pytest tests/sound -q` stays green (379 passed, 2 skipped at start).
- Fit renders use detune 0, drift 0, each note tuned to the sample's measured f0 (A4 within 380-480 Hz, `sound/tuning.py`), render rate = the WAV's rate.
- Trials run in separate processes (global state in `voicing`/`pipe`), every trial builds a fresh engine and core.
- Metric: SC on the time-averaged magnitude spectrum of the steady (loop) part, plus LSD in the objective; one gain per type, no per-note RMS matching. Stop when SC improves < 0.01 over a window of trials or at the trial cap.
- Hold-out = whole octaves (default: octaves of MIDI 36-47 and 72-83 held out). Nothing is auto-committed to `voicing.py`; the tool writes a patch file.
- Short messages, a commit and push after every task.

## Review Focus

1. A recording with no loop markers or a loop shorter than ~4 periods: fall back to envelope detection, and refuse (clear error) when the steady part is shorter than the analysis window.
2. Filename note differs from detected f0 by > 30 cents (wrong file name, octave error): warn, use the measured f0 for rendering.
3. Low notes where harmonics above 32 hold energy (synth limit): `measure` reports the energy above h32; the fit scores only the first 32 harmonics.
4. Optuna runs that plateau (hold-out SC stays high): report the plateau flag and the worst notes instead of silently returning "best".
5. Parallel trials corrupting each other through global voicing state: a test runs two different parameter sets in two processes and checks each against a serial result.

---

## File structure

- `sound/synth/voicing.py` (modify): `SpectrumParams`, per-type tilt, `TypeVoicing.params`.
- `sound/synth/pipe.py` (modify): use per-type tilt.
- `tools/voice_fit/__init__.py`, `__main__.py` (CLI: `measure | fit | attack | report`).
- `tools/voice_fit/samples.py`: discovery, loading, loop/attack segments, f0 check.
- `tools/voice_fit/measure.py`: harmonic amplitudes, CSV, plots.
- `tools/voice_fit/metric.py`: averaged spectrum, SC, LSD, objective.
- `tools/voice_fit/render.py`: render one note from candidate voicing.
- `tools/voice_fit/space.py`: per-type search space and applying a trial to a `TypeVoicing`.
- `tools/voice_fit/fit.py`: Optuna study, split, stopping, parallel processes.
- `tools/voice_fit/report.py`: per-note SC, patch and A/B WAVs.
- `requirements-tools.txt`, `.gitignore` (`fit_samples/`), `tests/tools/test_voice_fit_*.py`, `sound/README.md` "Voice fitting" section.

---

### Task 1: Parametric per-type spectrum

**Files:** Modify `sound/synth/voicing.py`, `sound/synth/pipe.py`; Test `tests/sound/test_voicing_params.py`.

**Interfaces:**
- Produces: `SpectrumParams` (frozen dataclass: `slope: float`, `tilt: float`, `formant_hz: float`, `formant_width_hz: float`, `formant_gain: float`, `low_weights: tuple[float, ...]` for harmonics 2..4, `tail_slope: float`; unused fields are 0). `TypeVoicing.params: SpectrumParams`, `TypeVoicing.spectrum` stays `Callable[[int, float], float]` built from the params by `make_spectrum(voice_type, params)`. `pitch_tilt(n, f0, tilt)` takes the per-type tilt (`SpectrumParams.tilt`, default `PITCH_TILT_PER_OCTAVE` = 0.4).

- [ ] **Step 1: Failing test** `test_default_spectra_unchanged`: for each type, `n` in 1..32 and `f0` in (65.4, 130.8, 261.63, 523.25, 1046.5), `voicing_for(t).spectrum(n, f0)` equals values captured from the current code (capture them into a JSON fixture `tests/sound/fixtures/voicing_spectra.json` in this step, from the committed `HEAD`, before editing). Also `test_pitch_tilt_per_type`: `pitch_tilt(8, 1046.5, 0.0) == 1.0` and tilt 0.4 matches the old value.
- [ ] **Step 2:** Run `python -m pytest tests/sound/test_voicing_params.py -q`. Expected: FAIL (no `SpectrumParams`).
- [ ] **Step 3:** Implement `SpectrumParams`, `make_spectrum`, and rebuild `VOICINGS` from per-type default params (values: principal slope 1.5 with n=2 x1.25, n=3 x1.1; flute low weights (0.07, 0.10, 0.025), tail 2.5; string slope 1.0, fundamental 0.7, boost 1.4 at 2000-4000 Hz as `formant_*`; reed slope 0.8, formant 1500/900/1.5; mixture slope 1.7). `pipe.build_pipe_data` passes `v.params.tilt`.
- [ ] **Step 4:** Run `python -m pytest tests/sound -q`. Expected: all pass.
- [ ] **Step 5:** Commit `feat(sound): parametric per-type spectrum`.

### Task 2: Sample discovery and loading

**Files:** Create `tools/voice_fit/__init__.py`, `tools/voice_fit/samples.py`, `requirements-tools.txt` (`optuna`, `matplotlib`), edit `.gitignore`; Test `tests/tools/test_voice_fit_samples.py`.

**Interfaces:**
- Produces: `@dataclass(frozen=True) class Sample: voice_type: str; midi: int; path: Path; rate: int; mono: numpy.ndarray; steady: slice; attack: slice; f0: float; named_f0: float; warnings: tuple[str, ...]`; `discover(root: Path, voice_type: str) -> list[Path]`; `load_sample(path: Path, voice_type: str) -> Sample`; `split_octaves(samples, holdout=(range(36,48), range(72,84))) -> tuple[list[Sample], list[Sample]]`.

- [ ] **Step 1: Failing tests** (synthetic WAVs written with `voicelib.wav.write_wav24` + a handwritten `smpl` chunk helper in the test): `test_loop_defines_steady_part` (loop frames 20000-60000 -> `steady == slice(20000, 60000)`), `test_no_loop_falls_back_to_envelope` (steady starts after the rise and ends before the fall), `test_f0_mismatch_warns` (file named 060 holding a 330 Hz tone -> warning text contains "cents", `f0` ~330), `test_short_steady_part_rejected` (loop of 100 frames -> `ValueError`), `test_split_octaves_holds_out_whole_octaves`.
- [ ] **Step 2:** Run the tests. Expected: FAIL (module missing).
- [ ] **Step 3:** Implement with `voicelib.wav.read_wav_info`/`read_frames` (mean of channels), `voicelib.pitch.measure_pitch` for f0, the largest loop as steady part, attack = first 300 ms; refuse a steady part shorter than 4 periods + one analysis window.
- [ ] **Step 4:** Run the tests. Expected: PASS.
- [ ] **Step 5:** Commit `feat(tools): voice_fit sample loading`.

### Task 3: Metric

**Files:** Create `tools/voice_fit/metric.py`; Test `tests/tools/test_voice_fit_metric.py`.

**Interfaces:**
- Produces: `avg_spectrum(x: ndarray, rate: int, f0: float, harmonics: int = 32) -> ndarray` (magnitudes of harmonics 1..harmonics from a Hann-windowed averaged spectrum, window >= 4 rate/f0, peak picked within +-25 cents of each harmonic); `spectral_convergence(ref, syn) -> float` (`||ref-syn||/||ref||` on those vectors); `lsd(ref, syn) -> float` (dB RMS difference); `objective(ref, syn, lsd_weight: float = 0.02) -> float`; `fit_gain(refs, syns) -> float` (one least-squares gain for a whole type, in dB).

- [ ] **Step 1: Failing tests:** `test_identical_signals_zero_distance`; `test_phase_and_noise_independent` (same harmonic amplitudes, random phases, added low noise: SC < 0.05); `test_sc_detects_brightness` (adding energy at harmonics 8-12 raises SC above 0.2); `test_harmonics_above_nyquist_zero`; `test_fit_gain_recovers_scale` (syn = ref x 0.5 -> gain +6.02 dB +-0.1).
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement the five functions with numpy only.
- [ ] **Step 4:** Run. Expected: PASS.
- [ ] **Step 5:** Commit `feat(tools): voice_fit metric`.

### Task 4: Candidate rendering

**Files:** Create `tools/voice_fit/render.py`; Test `tests/tools/test_voice_fit_render.py` (skips without the native build, like `tests/sound` native tests).

**Interfaces:**
- Consumes: `Sample` (Task 2); `TypeVoicing`/`SpectrumParams` (Task 1); `tools.render_synth.render`.
- Produces: `render_note(sample: Sample, voicing: TypeVoicing, hold_s: float) -> ndarray` (mono, at `sample.rate`): installs `voicing` for the type (and its tilt), zeroes detune/drift/jitter, sets A4 so the key frequency equals `sample.f0` (raises `ValueError` outside 380-480 Hz), uses a fresh engine/core every call, returns the steady-part-length window after the attack; `installed(voicing, voice_type)` context manager restoring `VOICINGS`, `pipe.HARMONIC_JITTER_DB`.

- [ ] **Step 1: Failing tests:** `test_render_is_deterministic` (twice -> identical arrays); `test_f0_matches_sample` (measured f0 of the render within 3 cents of `sample.f0`); `test_context_restores_state`; `test_two_processes_match_serial` (two parameter sets rendered in two `multiprocessing` processes equal the serial renders); `test_a4_out_of_range_raises`.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement on `render_synth.render` (build the `args` namespace it expects); retune via `TuningChanged`.
- [ ] **Step 4:** Run. Expected: PASS.
- [ ] **Step 5:** Commit `feat(tools): voice_fit candidate rendering`.

### Task 5: Measure command

**Files:** Create `tools/voice_fit/measure.py`, `tools/voice_fit/__main__.py`; Test `tests/tools/test_voice_fit_measure.py`.

**Interfaces:**
- Consumes: `load_sample`, `avg_spectrum`.
- Produces: `measure_type(root: Path, voice_type: str, out: Path) -> Path` writes `out/<type>-harmonics.csv` (rows: midi, f0, h1..h32 in dB re h1, `above_h32_db`, warnings) and `out/<type>-harmonics.png` (amplitude vs harmonic per note, vs pitch per harmonic); `mixture_ratios(sample: Sample, max_ranks: int = 8) -> list[float]` (frequency ratios of the strongest spectral peaks to the lowest one, merged within 10 cents). CLI: `python -m tools.voice_fit measure --type reed --samples fit_samples --out renders/fit`.

- [ ] **Step 1: Failing tests:** `test_csv_values` (synthetic sample with known harmonics -> dB values within 0.5 dB, 32 columns); `test_energy_above_h32_reported` (a 65 Hz tone with energy at 3 kHz -> `above_h32_db` > -30); `test_mixture_ratios` (tones at 1, 1.5, 2, 3 x f -> ratios `[1.0, 1.5, 2.0, 3.0]` within 0.01); `test_cli_measure_writes_files`.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement; matplotlib uses the Agg backend.
- [ ] **Step 4:** Run. Expected: PASS.
- [ ] **Step 5:** Commit `feat(tools): voice_fit measure`.

### Task 6: Search space and steady-state fit

**Files:** Create `tools/voice_fit/space.py`, `tools/voice_fit/fit.py`; Test `tests/tools/test_voice_fit_fit.py`.

**Interfaces:**
- Consumes: Tasks 1-4.
- Produces: `space.suggest(trial, voice_type, base: TypeVoicing) -> TypeVoicing` (steady parameters only: slope, tilt 0-1.2, tail slope; flute low weights; reed/string formant centre/width/gain; bounds from the default x [0.5, 2]); `fit.fit_type(samples_root, voice_type, trials: int, jobs: int, out: Path, seed: int = 1) -> FitResult` where `FitResult(train_sc: dict[int,float], holdout_sc: dict[int,float], best: TypeVoicing, gain_db: float, plateau: bool)`; objective = mean over training notes of `objective(...)` after one gain per type; the study uses SQLite storage under `out`, `jobs` worker processes, early stop when SC improves < 0.01 over the last 30 trials; `plateau = mean hold-out SC > 0.35 or worse than train by > 0.15`. CLI: `fit --type principal --trials 300 --jobs 4`.

- [ ] **Step 1: Failing tests:** `test_recovers_known_voicing` (reference samples rendered from a modified principal voicing, slope 1.2, tilt 0.2, then fit 60 trials, 2 jobs: hold-out SC < 0.1 and best slope within 0.3 of 1.2; marked `slow`); `test_early_stop` (flat objective stops before the trial cap); `test_plateau_flag` (reference with energy the model cannot express, e.g. odd harmonics only -> `plateau is True`); `test_seed_reproducible` (two serial runs, same best params).
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement; a worker is `fit._worker(study_name, storage, ...)` run through `multiprocessing` (spawn).
- [ ] **Step 4:** Run `python -m pytest tests/tools -q`. Expected: PASS. Then time one 100-trial run on synthetic data and write the figure in the task note (sets default trial counts).
- [ ] **Step 5:** Commit `feat(tools): voice_fit steady-state fit`.

### Task 7: Attack pass

**Files:** Modify `tools/voice_fit/space.py`, `tools/voice_fit/fit.py`; Create `tools/voice_fit/attack.py`; Test `tests/tools/test_voice_fit_attack.py`.

**Interfaces:**
- Produces: `attack.align(ref, syn, rate) -> int` (onset offset in samples by envelope cross-correlation); `attack.attack_features(x, rate, f0) -> ndarray` (log band envelopes of harmonics 1, 2-4, 5-10, 11+ over 300 ms in 10 ms steps); `fit.fit_attack(samples_root, voice_type, steady: TypeVoicing, trials, jobs, out) -> TypeVoicing` fitting `tau_ms`, `overshoot`, `overshoot_ms`, `chiff_gain`, `chiff_ms` with the steady constants frozen. Noise and chiff waveforms are not compared, only envelopes.

- [ ] **Step 1: Failing tests:** `test_align_recovers_offset` (shifted copy by 840 samples -> offset 840 +-8); `test_attack_features_shape`; `test_fit_attack_recovers_tau` (reference rendered with `tau_ms` doubled; fitted value within 25 %; `slow`).
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `python -m pytest tests/tools -q`. Expected: PASS.
- [ ] **Step 5:** Commit `feat(tools): voice_fit attack pass`.

### Task 8: Report, patch and A/B renders

**Files:** Create `tools/voice_fit/report.py`; Modify `tools/voice_fit/__main__.py`; Test `tests/tools/test_voice_fit_report.py`.

**Interfaces:**
- Produces: `write_report(result: FitResult, current: TypeVoicing, out: Path) -> Path` (markdown: SC per note train/hold-out, fitted vs current constants, plateau flag, worst 5 notes, energy above h32); `write_patch(result, out) -> Path` (a unified diff against `sound/synth/voicing.py`'s default params, applicable with `git apply`); `render_ab(result, root, out)` writes `A-current/` and `B-fitted/` WAVs (notes of the samples, via `render_synth.write_wav`). CLI `report --type ...`.

- [ ] **Step 1: Failing tests:** `test_patch_applies` (patch for a changed slope applies cleanly to a temp copy of `voicing.py` with `git apply --check`); `test_report_lists_plateau`; `test_ab_folders_created`.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `python -m pytest tests/tools tests/sound -q`. Expected: PASS.
- [ ] **Step 5:** Commit `feat(tools): voice_fit report and patch`.

### Task 9: Mixture stage (optional, last)

**Files:** Create `tools/voice_fit/mixture_fit.py`; Test `tests/tools/test_voice_fit_mixture.py`.

**Interfaces:**
- Produces: `read_ladder(folder: Path) -> tuple[float, ...] | None` (reads `ladder.txt` in `fit_samples/mixture/`, one footage ratio per line, e.g. `3`, `2`, `1.6`; returns `None` when absent); `fit_mixture(...)` fits `MIX_TOP_HZ`, `RANK_FALL_DB`, `spectrum` slope against a confirmed ladder only; refuses (`SystemExit` with the `measure` ratios printed) when no `ladder.txt` exists.

- [ ] **Step 1: Failing tests:** `test_refuses_without_ladder`; `test_reads_ladder`; `test_fit_recovers_rank_fall` (slow).
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement with the same fit loop.
- [ ] **Step 4:** Run `python -m pytest tests/tools -q`. Expected: PASS.
- [ ] **Step 5:** Commit `feat(tools): voice_fit mixture stage`.

### Task 10: Documentation and close

**Model:** controller runs the checks; Opus 5.5 (high) final review.

- [ ] **Step 1:** Add `sound/README.md` "Voice fitting" section (usage, sample layout, metric, limits) and a one-paragraph note in `CLAUDE.md` commands list for `python -m tools.voice_fit`.
- [ ] **Step 2:** Run `python -m pytest -q; cargo test --release --manifest-path native/organ_engine/Cargo.toml`. Expected: only the known failures; cargo passes.
- [ ] **Step 3:** Final whole-branch review, fixes, then `gh pr create --base main --head engine/plan-7c`. Never merge.

---

## Self-review notes

- Spec coverage: measure (T5), SC/LSD metric (T3), Optuna fit with hold-out and plateau (T6), attack pass (T7), patch/report/A-B (T8), mixture ladder (T9), parametric spectra (T1), loop-region samples (T2), process isolation (T4, T6). Review Focus items 1-5 are pinned in T2, T2, T5, T6 and T4.
- Interfaces: `Sample` (T2) is consumed by T4-T8; `FitResult` (T6) by T8; `TypeVoicing` by T1, T4, T6-T9.
