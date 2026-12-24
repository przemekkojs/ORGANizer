# Stage 7: Missing Stop from the Synthesizer Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A synthesized stop inside a sampled instrument, matched to its character.

**Architecture:** Sampler mode may hold synth voices. Matching runs the existing Fit once per reference and combines the results.

**Tech Stack:** Python, PySide6, pytest.

**Spec:** `docs/superpowers/specs/2026-12-24-stage-7-missing-voice-design.md`

**Depends on:** `feat/synth-fit` merged, stages 2–4 (same `sound/core.py` and protocol). **Estimate:** 1.5–2.5 h.

## Global Constraints

- No new analysis code, no engine change. The app process imports no numpy.
- Strength 0–100 %, default 100; 1–3 references; corrections stay within ±24 dB.

## Review Focus

1. One of three fits fails: nothing is applied, the reason is shown. (Task 3)
2. A voice removed or the profile changed while fitting: results are dropped. (Task 4)
3. The voice's type changes afterwards: the fit is removed (existing Fit rule). (Task 1)
4. A mixture as reference or target behaves as Fit does for mixtures. (Task 3)
5. Switching to synth mode and back keeps the flag. (Task 1)

---

### Task 1: Synthesized flag

**Files:** Modify `organizer/models/organ_objects.py` (`Voice.synthesized: bool`), `serialization.py`, `organ_components/voices.py`, `ui/panels/voices_panel.py`, `sound/protocol.py`; test `tests/test_voices_panel.py`.

- [ ] **Step 1:** Failing tests: persisted only when True; menu item "Synthesized" in sampler mode; "Parameters..." offered for such a voice; no "Voice silent" mark.
- [ ] **Step 2:** `python -m pytest tests/test_voices_panel.py -v` → FAIL. **Step 3:** Implement. **Step 4:** PASS. Commit.

### Task 2: Hybrid core

**Files:** Modify `sound/core.py`; test `tests/sound/test_core.py`.

- [ ] **Step 1:** Failing tests: in sampler mode a synthesized voice gets a synth `Voice` with its correction, is not in the load job, follows tuning changes; sampled voices are unaffected; changing the flag swaps the voice and restarts its keys.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement; scale its gain to the sampler level (`SAMPLER_GAIN_DB`). **Step 4:** PASS. Commit.

### Task 3: Combine fits

**Files:** Create `organizer/services/character_match.py`, `tests/test_character_match.py`.

**Consumes:** `sound.fit.protocol.FitRequest`, `FitResult`; `organizer.services.fit_session.FitSession`.
**Produces:** `combine(results: list[FitResult], strength: int) -> tuple[Correction, dict[str, float]]` (correction, measured `volume_db`/`noise`/`attack`, each moved from the parameter default by `strength` percent); `CharacterMatch(QObject)` running one `FitSession` request after another, signals `progress(int, int)`, `done(correction, measured)`, `failed(str)`.

- [ ] **Step 1:** Failing tests: two corrections of +6 and 0 dB → +3; strength 50 → half; strength 0 → zeros and default parameters; a failure stops the chain; cancel terminates the running fit.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement; each request uses the reference voice's type and footage. **Step 4:** PASS. Commit.

### Task 4: Dialog

**Files:** Create `organizer/ui/dialogs/match_character_dialog.py`; modify `ui/panels/voices_panel.py`; test `tests/test_match_character_dialog.py`.

**Consumes:** `apply_voice_fit(voice_id, correction, measured, source)`, `remove_voice_fit`.

- [ ] **Step 1:** Failing tests: 1–3 references listed from the profile's sampled voices; progress and Cancel; error shown; result applied with source "character"; stale result ignored; "Remove fit" restores the parameters.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement, following the Fit dialog. **Step 4:** `python -m pytest -q` → PASS. Commit `feat: match a synthesized stop to a sample set`.
