# Stage 2: Sampled Voicing Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Release limit per voice and per-key volume and tuning for sampled voices.

**Architecture:** Both extend `SampleVoiceRef` and `VoiceSample`. Per-key values change the layer's rate and gain in `SamplerVoice`; the release limit is a per-start parameter of the Rust sample source.

**Tech Stack:** Python, PySide6, Rust (`native/organ_engine`), pytest, cargo test.

**Spec:** `docs/superpowers/specs/2026-12-24-stage-2-voicing-design.md`

**Depends on:** nothing. **Estimate:** 1–2 h.

## Global Constraints

- Release limit 50–3000 ms or None; key volume -20..+10 dB; key tuning -50..+50 cents.
- Saved only when set; `ProfileStore.VERSION` is 9 (shared with projects 0a and 0b); engine `API_VERSION` is 10.
- `Engine::render` never allocates or blocks.

## Review Focus

1. A limit longer than the recorded release changes nothing. (Task 2)
2. Released again before the limit ends (same key repeated): both instances end cleanly. (Task 2)
3. A broken `notes` entry in a profile drops that entry only. (Task 1)
4. Changing only the limit restarts nothing and reloads nothing. (Task 3)
5. A key with offsets but outside the voice's compass is ignored. (Task 3)

---

### Task 1: Model and protocol

**Files:** Modify `organizer/models/sample_ref.py`, `sound/protocol.py`, `organizer/services/sound_service.py`, `organizer/services/profile_store.py`; test `tests/test_sample_ref.py`.

**Produces:** `SampleVoiceRef.release_ms: int | None = None`, `.notes: tuple[tuple[int, float, float], ...] = ()` (note, dB, cents, sorted); the same two fields on `VoiceSample`. Saved as `"release_ms"` and `"notes": {"48": [db, cents]}`.

- [ ] **Step 1:** Failing tests: round trip; default ref saves today's four keys only; out-of-range raises; `read_sample_ref` with one bad note entry keeps the others.
- [ ] **Step 2:** `python -m pytest tests/test_sample_ref.py -v` → FAIL. **Step 3:** Implement. **Step 4:** PASS. Commit.

### Task 2: Release limit in the engine

**Files:** Modify `native/organ_engine/src/{sample.rs,source.rs,engine.rs,command.rs,py.rs,lib.rs}`, `sound/native.py`, `sound/native_mixer.py`; test `sample.rs` tests, `tests/sound/test_native_mixer.py`.

**Produces:** `Engine.start(handle, source, bus, rate, gain, pan, release_limit_ms: float = 0.0)` (0 = full). The fade is linear over the last half of the limit and reaches silence at the limit.

- [ ] **Step 1:** Failing Rust tests: `limit_ends_the_voice_at_the_limit`, `limit_longer_than_release_is_identical`, `zero_is_identical`. Python: the mixer passes `release_limit_ms` from the layer.
- [ ] **Step 2:** `cargo test --manifest-path native/organ_engine/Cargo.toml` → FAIL. **Step 3:** Implement; held time and limit live in `VoiceState`. **Step 4:** `python tools/build_engine.py; python -m pytest tests/sound -q` → PASS. Commit.

### Task 3: Voice applies both

**Files:** Modify `sound/sampler_voice.py`, `sound/sources.py` (`Layer.release_limit_ms: float = 0.0`), `sound/core.py` (`_sampler_voice_changed`); test `tests/sound/test_core.py`.

**Consumes:** `VoiceSample.release_ms/notes`. **Produces:** `SamplerVoice.set_adjust(sample: VoiceSample)`.

- [ ] **Step 1:** Failing tests: note 48 with (+3 dB, +10 ct) has gain × 10^(3/20) and rate × 2^(10/1200), note 49 unchanged; changing only `release_ms` does not restart held keys and submits no load job.
- [ ] **Step 2:** `python -m pytest tests/sound/test_core.py -v` → FAIL. **Step 3:** Implement. **Step 4:** PASS. Commit.

### Task 4: Dialog

**Files:** Modify `organizer/ui/dialogs/sample_voice_dialog.py`, `ui/panels/voices_panel.py`; test `tests/test_sample_voice_dialog.py`.

**Produces:** `QCheckBox#sample-release-limited`, `QSlider#sample-release-ms`, `QTableWidget#sample-voice-keys`; `select_key(note: int)` connected to a virtual note listener while the dialog is open.

- [ ] **Step 1:** Failing tests: values round trip through `result_ref()`; "Full" gives None; `select_key(48)` selects the row; a zeroed row is not stored; the listener is removed on close.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement; the listener must not touch widgets off the UI thread (emit a queued signal). **Step 4:** `python -m pytest -q` → PASS. Commit `feat: voice sampled registers per key`.
