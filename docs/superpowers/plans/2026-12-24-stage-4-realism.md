# Stage 4: Sample Realism Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Recorded tremulants, several loops and attacks, noise voices.

**Architecture:** Additive `.voice` keys; the sample source gets a loop list; tremmed recordings and alternative attacks are extra sources chosen by the core at note start; noise roles are app state carried to the core.

**Tech Stack:** Python, Rust, PySide6, pytest, cargo test.

**Spec:** `docs/superpowers/specs/2026-12-24-stage-4-realism-design.md`

**Depends on:** stage 3, and project 0 tremolo (`KeyboardModulation`). **Estimate:** 4–6 h.

## Global Constraints

- Up to 8 loops; `.voice` version stays 1; sample sets untrusted and read-only; `render` never allocates.
- Take the next free `ProfileStore.VERSION` and `API_VERSION` at merge time.

## Review Focus

1. A voice with recordings for only some keys: other keys fall back to the LFO. (Task 3)
2. Loops of different phase: no click at the switch (each has its own baked crossfade). (Task 2)
3. The blower stops on Panic, engine off and profile change. (Task 5)
4. A recall that changes twenty registers gives one stop noise, not twenty. (Task 5)
5. The extra audio is counted in the RAM estimate and can be left unloaded. (Task 3)

---

### Task 1: Import

**Files:** Modify `voicelib/organ/{model.py,structure.py}`, `voicelib/{voicefile.py,importer.py,preview.py}`, `voicelib/archives/source.py`; tests in `tests/voicelib/`.

**Produces:** `LayerData.tremmed: TremmedData | None` (`attack`, `release`), `.loops: tuple[tuple[int, int], ...]`, `.attacks: tuple[tuple[int, AttackData], ...]` (max ms since release, ascending).

- [ ] **Step 1:** Failing tests: a tremmed rank pairs with its normal rank by stop and note; an unpaired one is still ignored; 10 loops → the 8 longest; `min_ms_since_close` attacks are kept; round trips; `needed_files`.
- [ ] **Step 2:** `python -m pytest tests/voicelib -q` → FAIL. **Step 3:** Implement. **Step 4:** PASS. Commit.

### Task 2: Several loops in the engine

**Files:** Modify `native/organ_engine/src/{sample.rs,sample_load.rs,py.rs,lib.rs}`, `sound/samples.py`.

**Produces:** `SampleSpec.loops: tuple[tuple[int, int, int], ...]` (start, end, crossfade); `SampleSource` picks the next loop with the voice's own random state.

- [ ] **Step 1:** Failing Rust tests: one loop → output as before; two loops → both visited within 100 passes; no sample step larger than in the source at a switch.
- [ ] **Step 2:** `cargo test ...` → FAIL. **Step 3:** Implement. **Step 4:** PASS, rebuild, `python -m pytest tests/sound -q`. Commit.

### Task 3: Tremmed recordings and repeat attacks in the core

**Files:** Modify `sound/{samples.py,sample_loader.py,sampler_voice.py,core.py}`; test `tests/sound/test_core.py`.

**Produces:** `SamplerVoice.pipe(note, tremmed: bool = False, ms_since_release: float | None = None)`; `SamplerConfig.tremmed: bool = True`.

- [ ] **Step 1:** Failing tests: Tremolo on → recorded source and a bus that skips the LFO for it; toggle restarts only voices with recordings; a repeat within the limit uses the alternative attack. The LFO bypass is a flag on `Engine.start` (`lfo: bool = True`); add its Rust test.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** PASS. Commit.

### Task 4: Noise role in the model

**Files:** Modify `organizer/models/organ_objects.py` (`Voice.noise_role`), `serialization.py`, `organ_components/voices.py`, `ui/panels/voices_panel.py`, `sound/protocol.py` (`VoiceAdded.noise_role: str | None`); test `tests/test_voices_panel.py`.

**Produces:** `OrganService.set_voice_noise_role(voice_id, role)` with role in `None, "blower", "stop", "key"`; submenu "Noise role" in the voice menu.

- [ ] **Step 1:** Failing tests: persisted only when set; unknown role loads as None; menu offered in sampler mode.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** PASS. Commit.

### Task 5: Noise playback

**Files:** Modify `sound/core.py`; test `tests/sound/test_core.py`.

- [ ] **Step 1:** Failing tests: blower starts when drawn and stops on `ReleaseAll`; one `DrawnState` with many changes → one stop noise; key noise on press and release, once per key even with several voices; role voices never sound as pipes.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement; the noise uses the first loaded key of the voice. **Step 4:** `python -m pytest -q` → PASS. Commit `feat: blower, stop and key noises`.
