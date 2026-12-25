# Stage 4: Sample Realism Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Recorded tremulants, several loops, noise voices.

**Architecture:** Additive `.voice` keys; the sample source gets a loop list; tremmed recordings are extra sources chosen by the core at note start; noise ranks are imported as voices with a role the user can change.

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

`voicelib/{names.py,voicefile.py,importer.py,preview.py,worker_protocol.py,worker_session.py}`,
`voicelib/organ/{model.py,structure.py,noises.py}`, `voicelib/compass/`; tests in `tests/voicelib/`.

`AttackData.loops`, `LayerData.tremmed: TremmedData | None` (`attack`, `release`),
`VoiceFile.noise_role: str | None`, `ImportChoices.tremmed`, noise voices with negative stop ids.

### Task 2: Several loops in the engine

`native/organ_engine/src/{sample.rs,py.rs}`, `sound/samples.py`: `SampleSpec.loops` of
`(start, end, crossfade)`; one loop plays exactly as before.

### Task 3: Tremulant recordings in the core

`Engine.start(..., lfo=True)` (a second bus sum that skips the LFO), `sound/{samples.py,
sample_loader.py,sampler_voice.py,core.py,native_mixer.py}`. `API_VERSION` 12.

### Task 4: Noise role in the app

`Voice.noise_role` (`ProfileStore.VERSION` 11), `OrganService.set_voice_noise_role`, voice menu
"Noise role" (sampler mode), instrument builder, import preview checkboxes, `VoiceAdded.noise_role`.

### Task 5: Noise playback

`sound/core.py`, `sound/samples.py`, `sound/sampler_voice.py`: blower, stop and key noise as in the
design; the blower stops on Panic, engine off and profile change.
