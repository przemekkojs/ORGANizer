# Voice fitting with a perceptual metric, then staged engine extensions

Date: 2026-12-21. Status: proposed.

## Intent

Mixture and string stops of the synthesizer sound "plastic". The fitter (`tools/voice_fit`) should find
better voicings, and show which engine features are still missing, **without listening tests**.

## Why the current fitter cannot do it

- It scores time-averaged amplitudes of harmonics 1..32 (SC + 0.02 LSD): noise, movement and everything
  above harmonic 32 are invisible.
- It renders with detune, drift and harmonic jitter switched off and never tunes noise.

## Evidence for the new metric

Experiment on the recordings of all five types (2026-12-21, throwaway script). Share of notes where the real
signal was closer to the reference than the fake one, mean over types (worst type):

| metric | second half of the same recording vs its static periodic copy | neighbouring pipe (retuned) vs current synth |
|---|---|---|
| MFCC-RMSE + ERB modulation | 100 % | 76 % (66 %) |
| multi-scale STFT + ERB modulation | 100 % | 75 % (62 %) |
| MFCC-RMSE | 100 % (98 %) | 71 % (57 %) |
| SC + 0.02 LSD (current) | 1 % (0 %) | 39 % (27 %) |

Limits of this evidence: the static copy is built from the harmonics SC measures; the current voicing was fitted
with SC + LSD; no metric rejected the static copy reliably against another pipe (best 49 %), so single pipes are
too variable to be targets; reaction to room sound and recording noise was not isolated. JTFS, CLAP and
Zimtohrli were not tried.

## Goals

1. The fitter optimises **MFCC-RMSE + ERB modulation** on the full audio.
2. It renders what the app plays and also tunes noise, drift, detune, harmonic jitter and the low-pass curve.
3. Targets describe a register, not a single pipe.
4. Engine features are added one at a time, each kept only if it measurably helps.

## Non-goals

- Attack and chiff fitting (`attack` keeps its own envelope distance).
- Mixture composition and breaks: `mixture-breaks` is unchanged; `mixture` searches the same two constants but
  scores with the new evaluator, like `fit`.
- Gradient-based fitting and a PyTorch copy of the synth.
- The sampler, reverb or app UI.

## Anti-goals

- A better score that comes from faking room sound with noise.
- A voicing applied automatically: the output stays a patch.

## Approaches

| | what | trade-off |
|---|---|---|
| A | swap the metric, engine unchanged | cheapest; stops at the model's limits (32 harmonics, noise not tied to the tone) |
| **B (chosen)** | A, then engine features one by one | shows what actually helps; several rounds, Rust changes |
| C | differentiable synth in PyTorch | handles hundreds of parameters; two synths to keep identical before we know what is missing |

## Stage 1: the fitter (engine sound unchanged)

**Features** (`tools/voice_fit/features.py`, new), from 1.5 s of steady mono audio, level-normalised to one RMS:

- MFCC 1..13, mean over time (librosa defaults, 20 computed; `librosa` added to `requirements-tools.txt`).
- ERB modulation: 32 gammatone magnitude bands 60 Hz..14 kHz, applied in the frequency domain (the IIR form
  is numerically unstable in the bass); Hilbert envelope at 2 kHz; depth (RMS / mean, clipped at 1.5) in octave
  modulation bands 2..500 Hz; bands weighted by mean envelope ^ 0.6.

**Targets.** For each knot of `LEVEL_KNOTS`, the mean features of the recordings within +-6 semitones. The synth
renders the same notes at the same pitches and its features are averaged the same way, so pitch cancels.

**Distance.** `mfcc / s_mfcc + mod / s_mod`, where `s_*` is that type's median distance between neighbouring
recordings (computed once from the recordings). Mean over knots.

**Speed.** A trial renders every third training note per knot (at least two). The first task of the
implementation measures seconds per trial; the number of trials follows from that.

**Parameters.** The current spectrum space, plus `noise_gain`, `noise_harmonic`, `noise_q`, `drift_cents`,
`drift_amp`, `drift_rate_hz`, `detune_cents`, the cutoff knots (lower bound twice the knot's fundamental, so the
string's 60 Hz knot cannot come back) and harmonic jitter. Jitter moves from the global `HARMONIC_JITTER_DB` to a
per-type `TypeVoicing` field with the same default, passed by keyword so that positional entries stay valid.
`report.patched_source` learns to write the new fields. The per-harmonic table and level curve are computed as
now; the table is kept only if the new distance on hold-out notes drops.

**Noise ceiling.** Per register, measure the power between harmonics relative to the power at harmonics. A
candidate whose value exceeds the recording's by more than 1 dB is penalised in proportion.

**Guards, reported for every fit:**

- static-copy check: the recording's other half must score closer than its static copy;
- a second metric that is never optimised, multi-scale STFT + ERB modulation;
- hold-out octaves as today (MIDI 36-47 and 72-83).

**CLI and outputs** are unchanged (`fit`, `report`, result JSON, patch, A/B WAVs); the report shows both metrics,
current vs fitted, train and hold-out. Old result files are not read by the new code. `--samples` points at the
recordings.

**Done when,** for each of the five types, the fitted voicing beats the current one on hold-out notes in both
metrics. A type that does not is reported as such and keeps its current voicing.

## Stage 2 onwards: engine features

Candidates: (a) harmonics above 32; (b) noise pulsing with the tone; (c) independent fluctuation of harmonic
groups.

Order is decided by a cheap offline experiment before any Rust work: add each feature in numpy on top of the
stage 1 render, fit only its one or two constants, and compare distances. The best one is implemented first.
A feature is kept when, after a refit, hold-out distance drops in both metrics for at least one type, gets worse
for none, and the engine perf tests still pass. Each implemented feature gets its own short design (engine
layout, `API_VERSION`, user parameters).

## Testing

- Features: finite on low notes; identical signals give 0; gain change gives 0; adding tremolo raises the
  modulation distance.
- Fitter: a synthetic "recording" rendered from known noise and drift values is fitted closer to those values
  than the start.
- Patch: new fields round-trip through `patched_source`; default jitter leaves rendered pipes unchanged.

## Left to the implementer

Module split inside `tools/voice_fit`, parameter ranges, penalty weight, trial counts.
