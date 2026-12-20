# Mixture break detector - design

Date: 2026-12-20. Status: awaiting approval. Branch: engine/plan-7c.

## Intent
Real mixtures repeat: every so often (a "break") the set of ranks shifts one step down the
harmonic ladder. The engine breaks every 6 semitones where `MIX_TOP_HZ` is exceeded
(`sound/synth/mixture.py:composition`), which does not match the recorded stop. A rough
per-note analysis of the 57 recordings in `fit_samples/mixture` shows the real breaks near
notes 48, 60 and 84 (Cs), with 72 unclear. The user wants a detector that finds the breaks
and the rank sets from the recordings of **any** mixture, because organ specs are usually
unknown. It may also become a PhD topic, so the method should be explainable and tested on
data with known answers.

## Goals
- From a stop's recordings (note names from filenames, a base note/footage), return segments:
  (first note, last note, ranks as ladder harmonics).
- Works without a preset ladder (ranks are integer harmonics of the 8' key; `ladder.txt` is
  only an optional prior).
- The engine uses the segment table instead of the formula when a stop has one; stops
  without a table keep today's behaviour.
- Verified on synthetic mixtures with known breaks, then on the real recording.

## Non-goals / anti-goals
- No change to the synthesis model, no new per-rank timbre, no release, no neural network.
- Not a general tool for non-mixture stops.
- Anti-goal: a detector that only reproduces the one stop (hard-coded 48/60/84).

## Approaches considered
- A. Per-note rank decomposition, then breaks: simple, but noisy per note (spurious ranks).
- **B. Break-by-break, then ranks (chosen by the user):** change-point detection on the
  notes x harmonics strength map, then rank decomposition of each segment's pooled median
  profile. Pooling removes per-note noise; data-driven breaks.
- C. Optuna over break notes: reuses the fitter but discrete, plateaus, explains nothing.

## Design
Package `tools/voice_fit/breaks.py` (numpy only, offline tool; engine side stays numpy-free).
1. Map: per note, harmonic strengths in dB (existing `metric` analysis), restricted to
   harmonics below the stop's taper limit; rows ordered by note.
2. Segmentation: change-point detection on the map (dynamic programming with a per-segment
   cost = within-segment variance of the profile after removing the smooth pitch tilt, and a
   penalty per break, chosen by a stability check, not hand-tuned per stop). Minimum
   segment length ~6 notes. Output: break notes.
3. Ranks per segment: pooled median profile fitted by non-negative least squares over
   integer-harmonic candidates with a sparsity threshold; ranks sorted, then validated as a
   consecutive run of the ladder where possible.
4. Output `MixtureLayout`: list of `Segment(first, last, ranks)`, saved as
   `renders/fit/mixture-breaks.json`; `report` writes a patch adding a table
   `BREAKS = ((first, ranks), ...)` to `mixture.py` and `composition()` uses it when set.
5. `python -m tools.voice_fit mixture-breaks --type mixture`.

## Validation
- Synthetic: render mixtures through the engine with known breaks (several layouts, with
  per-note level jitter and noise); detector must recover the breaks within +-1 note and the
  ranks exactly, as a test.
- Real: expect breaks near 48/60/84; report disagreements instead of forcing them.
- Existing tests keep passing; compositions fixture updated.

## Constraints
Dry whole-WAV samples, no committed audio, PR #18 stays unmerged, commit and push per task.

## Left to the builder
Segmentation penalty selection details, NNLS threshold, JSON schema, how `composition()`
falls back near segment edges.
