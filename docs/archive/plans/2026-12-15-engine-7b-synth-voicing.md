# Organ Engine Plan 7b: Synth Voicing by Ear Implementation Plan

> **For agentic workers:** This plan is interactive. It runs in ONE session with the user, executed by the controller itself (superpowers:executing-plans), not by subagents, because every decision depends on what the user hears. Steps use checkbox (`- [ ]`) syntax for tracking.

> **Process (mandatory):** read `docs/superpowers/plans/2026-12-15-engine-process.md` first: models, a commit, push and summary after every task, a pull request at the end, short messages.

**Goal:** Tune the synthesizer's five voice models, its parameter ranges, and the swell and tremolo curves by ear with the user, until each model at default parameters sounds like a credible organ stop and the sliders' ranges are musically useful.

**Architecture:** No new code. The session changes only voicing constants, renders WAV files with `tools/render_synth.py` (plan 7), the user listens and answers, and each accepted change is committed with its render hash. One hypothesis per iteration, with A/B files.

**Tech Stack:** `tools/render_synth.py`, `organ_engine`, Python 3.11+, the user's audio player or `--play`.

**Spec:** `docs/superpowers/specs/2026-12-15-organ-engine-design.md`, section 9 ("Etap końcowy: narzędzie renderujące próbki WAV każdego modelu, odsłuch i strojenie z użytkownikiem") and section 14 (curves "do strojenia na ucho"). Requires plans 2 and 7 merged.

## Global Constraints

- Editable files only: `sound/synth/voicing.py`, the mapping constants in `sound/synth/params.py` (`BRIGHT_DB_PER_BAND`, `SHARP_DB`, `TREBLE_DB_PER_OCTAVE` and the `live_block` formulas), `sound/synth/mixture.py` (`MIX_TOP_HZ`, the rank-gain taper), `sound/expression.py`, the Rust bus constants of plan 2 (`SWELL_SMOOTH_MS`, `TREMOLO_ON_MS`, `TREMOLO_OFF_MS`, `TREMOLO_TONE_HZ`, `SWELL_Q`), and `sound/README.md` (a "Voicing" section). A structural change (a new band, a new envelope stage, a new parameter) is out of scope: write it down as a follow-up for the user and continue.
- After every accepted change: `python -m pytest tests/sound -q` passes (structural tests: Nyquist, loudness compensation, ranges, determinism). A Rust constant change also needs `python tools/build_engine.py` and `cargo test --release --manifest-path native/organ_engine/Cargo.toml`.
- Renders are never committed (`renders/` is git-ignored); no third-party recordings enter the repository.
- The user decides; the controller proposes. Never apply two changes between two listening rounds, or the user cannot tell which one they heard.
- Known failures (plan 1) stay the gate for the final full run.

## Review Focus

1. Levels between models drift while each model is voiced alone, so a principal 8' + flute 8' + reed 8' registration ends up unbalanced. The registration check in Task 6 renders mixed chords at the end.
2. Default parameters sound good only on the middle octave. Every round renders notes 36, 48, 60, 72, 84 (manual) and, for 16' and 8' pedal voices, 24 and 36.
3. Slider extremes (0 and 1) are unusable (harsh, inaudible or clipping). Task 7 renders every slider at 0, 0.25, 0.5, 0.75, 1 for one principal and one reed.
4. Listening fatigue or inconsistent playback level. Every round reports file peaks, and the controller reminds the user to keep the playback volume fixed for the session.
5. A voicing change silently breaks Nyquist safety or loudness compensation. Pinned by the existing `tests/sound` structural tests run after each change.

---

## Session protocol (every task follows it)

1. Render the current state into `renders/<task>/<round>-A/`, and the one proposed change into `renders/<task>/<round>-B/`, with identical arguments (`index.txt` records each `voicing.py` hash).
2. Tell the user the two folders, what changed in one sentence, and what to listen for (for example "attack of the lowest note", "brightness of the top octave"). Ask for an answer of the form: A / B / neither, plus free words.
3. Translate the user's words into at most one next hypothesis. Use the "word -> constant" table below; when a word fits several constants, ask a short clarifying question rather than guessing.
4. When the user accepts B: apply it, run `python -m pytest tests/sound -q`, and commit (`voicing(<type>): <what> (<user's words, short>)`). When the user rejects both: revert, and try the next hypothesis or move on if the user is satisfied.
5. Stop a task when the user says the model is good enough, or after the user calls time; record open wishes in the task's notes in `sound/README.md` "Voicing".

Word -> first constant to try:

| User says | Constant (in `voicing.py` unless stated) |
|---|---|
| "electronic", "static", "too clean" | `drift_cents`, `drift_amp`, `HARMONIC_JITTER_DB`, `noise_gain` |
| "chiffy", "spitty", "too much attack noise" | `chiff_gain`, `chiff_q`, `chiff_ms` |
| "dull attack", "slow to speak" | `tau_ms`, `overshoot` |
| "harsh", "buzzy", "nasal" | `spectrum` exponent, reed formant centre/width, `SHARP_DB` (params) |
| "dull", "woolly", "covered" | `spectrum` exponent, string formant boost |
| "hissy", "airy" | `noise_gain`, `noise_q`, `noise_harmonic` |
| "clicks at release", "cut off" | `release_ms` |
| "too wide", "phasey", "seasick" | `pan_spread`, `detune_cents`, `drift_cents` |
| "mixture screams", "too high" | `MIX_TOP_HZ`, mixture rank taper |
| "mixture breaks are audible" | `MIX_TOP_HZ` (moves breaks), rank taper |
| "swell does too little / too much" | `SWELL_CLOSED_DB`, `SWELL_CURVE`, `SWELL_CLOSED_CUTOFF_HZ` (expression.py) |
| "tremolo too fast / deep / wobbly" | `TremoloParams` defaults (expression.py), `TREMOLO_ON_MS` |

---

### Task 0: Session setup and baseline

**Model:** controller only (Sonnet 5.5, medium).

- [ ] **Step 1: Check the build and tests**

Run: `python tools/build_engine.py --check; python -m pytest tests/sound -q`
Expected: `organ_engine up to date`; all pass.

- [ ] **Step 2: Ask the user how they will listen** (headphones or speakers, which player, `--play` or files) and agree to keep the playback volume fixed for the whole session.

- [ ] **Step 3: Render the baseline set**

Run, for each type in principal, flute, string, reed (footage 8) and mixture (footage 2): `python tools/render_synth.py --type <t> --out renders/baseline/<t>`, plus `--legacy` versions into `renders/baseline/<t>-legacy`.
Expected: five synth folders and five legacy folders, each with `index.txt`.

- [ ] **Step 4: First impressions.** Ask the user to rank the five models from "most convincing" to "least", and to name the worst trait of each in a few words. Order Tasks 1–5 worst-first.

---

### Tasks 1–5: One model each (principal, flute, string, reed, mixture)

**Model:** controller only (Sonnet 5.5, medium). The judgement is translating the user's words into DSP constants; a subagent cannot ask the user.

For each model, in the order from Task 0 Step 4:

- [ ] **Step 1: Steady tone round.** `--sequence single --notes 36,48,60,72,84 --hold 2.5`. Focus: timbre of the sustained sound across the compass (spectrum, band balance, string formant, reed formant). Iterate with the session protocol.
- [ ] **Step 2: Attack round.** `--sequence repeat --notes 48` and `--sequence scale --notes 48,72`. Focus: speech (tau, overshoot, chiff). Iterate.
- [ ] **Step 3: Life round.** `--sequence chord --notes 48,52,55,60 --hold 4`. Focus: drift, detune, noise, width at default. Iterate.
- [ ] **Step 4: Footage check.** Render the same model at 16', 4' and 2' (flutes also at 2 2/3'; the tierce 1 3/5' can be rendered as a flute footage but tierce mixture ranks are not modelled). The user confirms the pitch-scaling exponents (bass slower, treble quicker) sound natural.
- [ ] **Step 5: Mixture only:** render IV 2', III 1 1/3' and VI 2' as a scale from note 36 to 96 to hear every break, then the chord over a principal 8' + 4' (render each voice separately with identical arguments, then mix them with a small numpy one-liner into `renders/.../registration.wav`; the one-liner stays in the scratchpad, not in the repo). Focus: break smoothness and crown.
- [ ] **Step 6: Commit and note.** Commit accepted changes; add a short paragraph to `sound/README.md` "Voicing": what changed and why, in the user's words.

---

### Task 6: Registration balance

**Model:** controller only (Sonnet 5.5, medium).

- [ ] **Step 1:** Render the same chord (48, 55, 60, 64) for: principal 8'; principal 8' + 4'; principal chorus 8' + 4' + 2' + mixture IV; flute 8' + 4'; string 8' + flute 8'; reed 8' + principal 8'. Use one render per voice and mix in the scratchpad as in Task 5.
- [ ] **Step 2:** Ask the user which voices stand out or vanish, and adjust only `level` values in `voicing.py`. Iterate until balanced; commit.

---

### Task 7: Parameter ranges

**Model:** controller only (Sonnet 5.5, medium).

- [ ] **Step 1:** For principal 8' and reed 8', note 48 single: `--vary aggression=0,0.25,0.5,0.75,1`, then brightness, width, and the advanced noise, attack, release and progression (progression over notes 36,60,84).
- [ ] **Step 2:** The user marks, per slider, whether 0 and 1 are both usable and whether 0.5 is the most "normal". Adjust the mapping constants in `params.py` (`BRIGHT_DB_PER_BAND`, `SHARP_DB`, `TREBLE_DB_PER_OCTAVE`, the `L_ATTACK`/`L_OVERSHOOT`/`L_CHIFF`/`L_NOISE` formulas). Run `python -m pytest tests/sound -q` (the loudness-compensation test must hold); commit.

---

### Task 8: Swell and tremolo curves (plan 2 constants)

**Model:** controller only (Sonnet 5.5, medium).

- [ ] **Step 1:** Principal 8' chord: `--swell` at 0, 32, 64, 96, 127. The user judges the loudness steps (is the middle of the pedal the middle of the effect?) and the darkening at 0. Adjust `SWELL_CLOSED_DB`, `SWELL_CURVE`, `SWELL_CLOSED_CUTOFF_HZ`.
- [ ] **Step 2:** Flute 8' and principal 8' chord with `--tremolo`. The user judges rate, depth and tone. Adjust `TremoloParams` defaults; `TREMOLO_ON_MS`/`TREMOLO_OFF_MS` need a rebuild (`python tools/build_engine.py`; `cargo test --release ...`).
- [ ] **Step 3:** Commit.

---

### Task 9: Live check in the app

**Model:** controller only (Sonnet 5.5, medium), with the user playing.

- [ ] **Step 1:** The user starts ORGANizer with a real keyboard and a Synthesizer profile. They draw a principal chorus, hold a chord, open "Parameters..." and drag each slider. Ask: any zipper noise, clicks, re-attacks or delay? Any CPU meter spikes? Then play a full tutti on keys never played before (prewarm check).
- [ ] **Step 2:** Problems that are constants (for example glide too slow) are fixed here: `PARAM_GLIDE_MS` (Rust, rebuild). Anything else is written as a follow-up for the user (no structural change in this plan).

---

### Task 10: Close the session

**Model:** controller runs the checks; final review by Opus 5.5 (high) (a fresh reviewer reads the diff: only allowed files changed, tests pass, the "Voicing" notes match the commits).

- [ ] **Step 1: Run the full suite and crate tests**

Run: `python -m pytest -q; cargo test --release --manifest-path native/organ_engine/Cargo.toml`
Expected: only the three known pytest failures; cargo passes.

- [ ] **Step 2: Check the scope**

Run: `git diff --stat <branch start>..HEAD`
Expected: only the files listed in Global Constraints.

- [ ] **Step 3:** Report to the user: what changed per model, open wishes and proposed follow-ups.

---

## Execution models

See `2026-12-15-engine-process.md`. Controller and per-task: Sonnet 5.5 / Haiku 5.5 as above. Final whole-branch review: Opus 5.5, high effort, writes no code.
