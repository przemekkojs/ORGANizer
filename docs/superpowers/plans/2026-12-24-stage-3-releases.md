# Stage 3: Releases by Key Duration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Short notes get short-note releases.

**Architecture:** Additive `.voice` key from the importer, carried in `SampleSpec`, chosen by the Rust sample source from its own held-time counter.

**Tech Stack:** Python, Rust, pytest, cargo test.

**Spec:** `docs/superpowers/specs/2026-12-24-stage-3-releases-design.md`

**Depends on:** stage 2 (same release path and `VoiceState`). **Estimate:** 1.5–2.5 h.

## Global Constraints

- At most 4 entries besides `release`; `.voice` version stays 1; sample sets are read-only and untrusted.
- Take the next free engine `API_VERSION` at merge time.

## Review Focus

1. A missing or unreadable short release falls back to the long one and is reported. (Task 1)
2. More than 4 in the definition: keep the ones spread over the range (shortest and longest included). (Task 1)
3. A voice imported before this stage sounds unchanged. (Task 2)
4. A ZIP import extracts the short release files too. (Task 1)
5. The RAM limit is respected with the extra data. (Task 4)

---

### Task 1: Import

**Files:** Modify `voicelib/organ/{model.py,structure.py}` (`_release`), `voicelib/{voicefile.py,importer.py,preview.py}`, `voicelib/archives/source.py` (`needed_files`); test `tests/voicelib/test_structure.py`, `test_importer.py`, `test_voicefile.py`.

**Produces:** `ReleaseChoice.max_hold_ms: float | None`; `LayerChoice.short_releases: tuple[ReleaseChoice, ...]`; `LayerData.releases_by_hold: tuple[tuple[int, ReleaseData], ...] = ()`.

- [ ] **Step 1:** Failing tests: definition with limits 150, 500, none → `release` = the unlimited one, two entries ascending; six limits → four kept; round trip; unreadable short file → entry dropped, `Problem` added; `needed_files` lists all.
- [ ] **Step 2:** `python -m pytest tests/voicelib -q` → FAIL. **Step 3:** Implement. **Step 4:** PASS. Commit.

### Task 2: Specs

**Files:** Modify `sound/samples.py`, `sound/sample_loader.py`; test `tests/sound/test_samples.py`.

**Produces:** `ShortRelease(max_hold_ms: int, path: str, format: Format, start: int, end: int, rate_mul: float, xfade_ms: float)`; `SampleSpec.short_releases: tuple[ShortRelease, ...] = ()`; included in `estimated_bytes()` and `to_native()`.

- [ ] **Step 1:** Failing tests: plan carries both entries; the estimate grows by their pages; a voice without the key gives the same spec as before.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** PASS. Commit.

### Task 3: Engine

**Files:** Modify `native/organ_engine/src/{sample.rs,sample_load.rs,py.rs,lib.rs}`, `sound/native.py`.

**Produces:** `SampleParts.short: &[ShortPart]`; `SampleSource` holds up to 4 segments with their align tables; `release()` picks by the voice's held milliseconds (accumulated in `render` during sustain).

- [ ] **Step 1:** Failing Rust tests: held 100 ms → segment 150; held 300 ms → segment 500; held 2 s → long release; no short entries → unchanged output.
- [ ] **Step 2:** `cargo test ...` → FAIL. **Step 3:** Implement. **Step 4:** `python tools/build_engine.py; python -m pytest tests/sound -q` → PASS. Commit.

### Task 4: Setting

Replaced on 2026-12-24 by the owner's decision: no Engine tab switch, but the import option
"Import multiple releases" (`ImportChoices.multiple_releases`). The steps below were not done.

**Files:** Modify `organizer/ui/theming/settings.py` (`UiSettings`), `sound/protocol.py` (`SamplerConfig.short_releases: bool = True`), `sound/core.py`, `ui/panels/engine_panel.py`; test `tests/test_sound_service.py`, `tests/sound/test_sample_loader.py`.

- [ ] **Step 1:** Failing tests: unchecked → specs built without short releases and a reload job; setting persisted.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement checkbox `engine-short-releases`. **Step 4:** `python -m pytest -q` → PASS. Commit `feat: load releases by key duration`.
