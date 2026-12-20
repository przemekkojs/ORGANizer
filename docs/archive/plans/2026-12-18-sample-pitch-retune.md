# Sample Pitch Retune Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Layers whose recording is far from their key slot (Lipiny: 212 of 1308) play at the slot's pitch, with natural detunes kept.

**Architecture:** A numpy-free rule in `sound/sample_pitch.py` turns a layer's recorded pitch into `retune_cents`; `plan_voice` computes it from the `.voice` fields, the loader carries it, and `SamplerVoice` adds it to the playback rate's cents. No file, format or CPU change.

**Tech Stack:** Python 3.11+, pytest.

**Spec:** `docs/superpowers/specs/2026-12-18-sample-pitch-mismatch-design.md`

## Global Constraints

- `MISMATCH_CENTS = 50.0`; correction is full (`retune = -deviation`), only at or above the threshold.
- Deviation = `1200*log2(pitch_hz/nominal_hz) - 1200*log2(source.a4_hz/440) - source.offsets_cents[sounding_note % 12]`.
- No correction when `source.source == "unknown"`, or `pitch_hz`, `nominal_hz` or `sounding_note` is `None`.
- `sound/` stays numpy-free in these modules; the sample bank key (`SampleSpec`) is unchanged.
- Known failures on the base: `tests/test_engine_benchmark.py::test_no_loss_at_1000_msgs_per_second_mixed`, `::test_keyboard_path_p99_under_2ms`, `tests/test_theme_integration.py::test_full_window_builds_with_stylesheet_applied`. Gate: no other failure.
- Branch `fix/sample-pitch-retune` from `main` (plan 6 is not merged and not needed).

## Review Focus

1. A celeste rank (deviation 10-40 cents) must keep its detune. Pinned by Task 1 `test_natural_deviation_is_kept`.
2. A set with another A4 (444.74) must not look mismatched. Pinned by Task 1 `test_source_a4_and_temperament_are_removed_first`.
3. Mixture/harmonic layers (nominal from the harmonic) and unpitched layers. Pinned by Task 1 `test_missing_data_gives_no_retune`.
4. Unknown source tuning plays recorded pitch, as before. Pinned by Task 1 `test_unknown_source_tuning_is_not_retuned`.
5. A changed A4 or `SampleVoiceRef.cents` must still add on top. Pinned by Task 2 `test_retune_adds_to_the_voice_cents`.

---

### Task 1: The rule

**Files:**
- Modify: `sound/sample_pitch.py`
- Test: `tests/sound/test_sample_pitch.py`

**Interfaces:**
- Produces: `MISMATCH_CENTS: float = 50.0` and `retune_cents(sounding_note: int | None, nominal_hz: float | None, pitch_hz: float | None, source: SourceTuning) -> float` (0.0 = leave alone).

- [ ] **Step 1: Write the failing tests** (a helper `cents(r) = 1200*math.log2(r)`; `SourceTuning(444.74, (0.0,)*12, "measured", None, 10)` unless stated)

```python
def test_natural_deviation_is_kept()              # pitch 35 cents above the slot (celeste) -> 0.0
def test_mismatch_is_corrected_fully()            # key G#2 recorded at G2 (-83 cents) -> +83 (approx 1e-6); -3.8 semitones -> +380
def test_threshold_is_inclusive_at_50_cents()     # 49.9 -> 0.0, 50.1 -> corrected
def test_source_a4_and_temperament_are_removed_first()
    # pitch = nominal * 444.74/440 * 2**(offset/1200) with offsets_cents[pc] = 12 -> 0.0 (A4 and temperament are not a mismatch)
def test_unknown_source_tuning_is_not_retuned()   # source "unknown", 300 cents off -> 0.0
def test_missing_data_gives_no_retune()           # pitch_hz None / nominal_hz None / sounding_note None -> 0.0
```

- [ ] **Step 2: Run** `python -m pytest tests/sound/test_sample_pitch.py -q`. Expected: the new tests FAIL (`ImportError: retune_cents`).
- [ ] **Step 3: Implement** `retune_cents` and `MISMATCH_CENTS` in `sound/sample_pitch.py` exactly per Global Constraints (`import math` only).
- [ ] **Step 4: Run** the same command. Expected: PASS (the existing `test_module_is_numpy_free` too).
- [ ] **Step 5: Commit** `git add sound tests && git commit -m "feat(sound): retune rule for layers recorded far from their slot"`

### Task 2: Plan, loader, playback

**Files:**
- Modify: `sound/samples.py` (`LayerPlan` at line 74, `plan_voice` line 156), `sound/sample_loader.py:334`, `sound/sampler_voice.py` (`LoadedLayer` line 15, `SamplerVoice.pipe` line 59), `sound/README.md`, `CLAUDE.md` (Sampler mode bullet)
- Test: `tests/sound/test_samples.py`, `tests/sound/test_sampler_voice.py`, `tests/sound/test_sample_loader.py`

**Interfaces:**
- Consumes: Task 1 `retune_cents`.
- Produces: `LayerPlan.retune_cents: float = 0.0` and `LoadedLayer.retune_cents: float = 0.0` (both the last field, defaulted so existing constructors keep working).

- [ ] **Step 1: Write the failing tests**

```python
# tests/sound/test_samples.py
def test_plan_voice_sets_retune_for_a_mismatched_layer(mini_library)
    # replace one layer's pitch_hz by nominal_hz * 2**(-1.8/12) -> plan.keys[k][0].retune_cents ~ +180;
    # a layer 20 cents off and the others -> 0.0; the SampleSpec of the changed layer equals the unchanged one's modulo that layer
# tests/sound/test_sample_loader.py
def test_loaded_layer_carries_retune_cents()      # a LayerPlan with retune_cents=180 loads into LoadedLayer.retune_cents == 180
# tests/sound/test_sampler_voice.py
def test_retune_adds_to_the_voice_cents()
    # LoadedLayer(retune_cents=180) with VoiceSample cents=10: pipe(note).layers[0] rate == playback_rate(..., cents=190)
```

- [ ] **Step 2: Run** `python -m pytest tests/sound/test_samples.py tests/sound/test_sampler_voice.py tests/sound/test_sample_loader.py -q`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement** — `plan_voice` fills `retune_cents(layer.sounding_note, layer.nominal_hz, layer.pitch_hz, voice.source_tuning)`; `SampleLoader` copies it into `LoadedLayer`; `SamplerVoice.pipe` passes `self.sample.cents + layer.retune_cents` to `playback_rate`. One sentence on the rule in `sound/README.md` and in the Sampler bullet of `CLAUDE.md` (recorded pitch is ignored below 50 cents, corrected at or above).
- [ ] **Step 4: Run** `python -m pytest tests/sound -q`. Expected: PASS (slow tests included only if they ran before).
- [ ] **Step 5: Real set check** (not a test): `python -m tools...` is not needed; run once in a REPL against `~/.organizer/library/lipiny/viola-di-gamba-8-fu.voice`: keys 44 and 50 give `retune_cents` of about +82 and +181. Report the numbers.
- [ ] **Step 6: Full gate** `python -m pytest -q -m "slow or not slow"`. Expected: only the three known failures.
- [ ] **Step 7: Commit** `git add sound tests CLAUDE.md && git commit -m "feat(sound): retune mismatched sample layers on playback"`
