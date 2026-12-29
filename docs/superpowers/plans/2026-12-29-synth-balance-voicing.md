# Synth Balance, Part 1 (Voicing) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Softer treble, fuller lowest pipes and a 3 dB louder pedal in the synthesizer.

**Architecture:** The pitch rules are a new numpy-free module `sound/synth/balance.py`, applied inside `sound/synth/pipe.py` `_shape`, so tables, noise, chiff, the fitter and `harmonic_amplitudes` all see them. The pedal boost is a note gain the core applies to synth pipes only. No Rust, protocol, model or UI change.

**Tech Stack:** Python 3.11+, numpy (in `pipe.py` only), pytest.

**Spec:** `docs/superpowers/specs/2026-12-29-synth-balance-design.md` (part 1 only; part 2, the division sliders, gets its own plan after `feature/floating-division` is merged).

## Global Constraints

- Work on branch `feature/synth-balance` in `.claude/worktrees/synth-balance`; never touch the main checkout.
- The worktree has no engine build: run `python tools/build_engine.py` once before the first test run.
- Level: `-4.5 * log2(f0 / 261.63)` dB above 261.63 Hz, 0 below.
- High harmonics: `-2.25 * log2(fn / 2000)` dB above 2000 Hz, 0 below.
- Lowest pipes: `w = clamp(log2(130 / f0), 0, 1)`; harmonics 2..6 floored at -12, -16, -20, -24, -28 dB of the fundamental (linear floor times `w`), then all five `+3 * w` dB; added after the level is normalised.
- Pedal: synth pipes on a pedal keyboard +3 dB on top of the placement boost; sampled pipes unchanged.
- Per pipe; a mixture rank uses its own `f0`.
- `balance.py` imports no numpy. The user manual is not touched.

## Review Focus

- Very low pipes (32', f0 near 16 Hz): `w` stays 1, no runaway boost.
- Very high pipes (1' at the top keys, mixture ranks): quieter but still audible and finite.
- A pedal keyboard before any `PlacementChanged`: plays with no extra gain, no error.
- Blower, stop and key noises (sampled) on the pedal: not boosted.
- A full pedal chord with the fuller harmonics: no new clipping (existing limiter tests stay green).

---

### Task 1: Treble rules

**Files:**
- Create: `sound/synth/balance.py`
- Modify: `sound/synth/pipe.py` (`_shape`)
- Test: `tests/sound/test_synth_balance.py` (new), `tests/sound/test_synth_pipe.py`

**Interfaces:**
- Produces: `balance.level_db(f0: float) -> float`, `balance.harmonic_db(fn: float) -> float` (both <= 0). `pipe.py` calls them as `balance.level_db(...)` (module import), so tests can monkeypatch them.

- [ ] **Step 1: Write the failing tests**

```python
import math

import pytest

from sound.synth import balance
from sound.synth.layout import S_CHIFF_GAIN, S_NOISE_GAIN
from sound.synth.pipe import build_pipe_data, harmonic_amplitudes


def test_level_falls_above_middle_c():
    assert balance.level_db(65.0) == 0.0 == balance.level_db(261.63)
    assert balance.level_db(523.26) == pytest.approx(-4.5)
    assert balance.level_db(2093.04) == pytest.approx(-13.5)
    assert balance.harmonic_db(2000.0) == 0.0
    assert balance.harmonic_db(8000.0) == pytest.approx(-4.5)


def test_high_pipe_is_softer_with_a_softer_top(monkeypatch):
    args = (1, "principal", 84, 1046.52, 0, 1.0, 48000)
    amps = harmonic_amplitudes(*args)
    statics = build_pipe_data(*args).statics
    monkeypatch.setattr(balance, "level_db", lambda f: 0.0)
    monkeypatch.setattr(balance, "harmonic_db", lambda f: 0.0)
    flat = harmonic_amplitudes(*args)
    assert amps[0] / flat[0] == pytest.approx(10 ** (-9 / 20), rel=1e-6)
    top = -9 - 2.25 * math.log2(2 * 1046.52 / 2000)
    assert amps[1] / flat[1] == pytest.approx(10 ** (top / 20), rel=1e-6)
    for i in (S_CHIFF_GAIN, S_NOISE_GAIN):
        assert statics[i] / build_pipe_data(*args).statics[i] == pytest.approx(10 ** (-9 / 20), rel=1e-5)


def test_the_highest_pipe_stays_audible():
    amps = harmonic_amplitudes(1, "flute", 96, 16744.0, 0, 1.0, 48000)
    assert 0.0 < amps[0] < 1.0
```

- [ ] **Step 2: Run** `python -m pytest tests/sound/test_synth_balance.py -q`. Expected: FAIL, no module `sound.synth.balance`.
- [ ] **Step 3: Implement** the two functions (constants named at the top of `balance.py`) and apply them in `_shape`: `level_db` multiplies `rank_gain` next to `level_curve_gain`; `harmonic_db((i + 1) * f0)` multiplies `amps` **after** `scale` is computed, so the cut is not normalised away.
- [ ] **Step 4:** In `test_steady_rms_matches_the_type_level`, monkeypatch `balance.harmonic_db` to return 0.0 (the test is about the type level).
- [ ] **Step 5: Run** `python -m pytest tests/sound -q`. Expected: PASS. A further failure that only reflects the new levels at high pitch is fixed the same way; anything else is a bug.
- [ ] **Step 6: Commit** `feat(sound): softer treble in the synthesizer`

### Task 2: Fuller lowest pipes

**Files:**
- Modify: `sound/synth/balance.py`, `sound/synth/pipe.py` (`_shape`)
- Test: `tests/sound/test_synth_balance.py`

**Interfaces:**
- Produces: `balance.low_weight(f0: float) -> float` (0..1), `balance.reinforce(amps: list[float], f0: float) -> list[float]` (a new list; index 0 is the fundamental).

- [ ] **Step 1: Write the failing tests**

```python
def db(x):
    return 10 ** (x / 20)


def test_low_weight():
    assert balance.low_weight(261.63) == 0.0 == balance.low_weight(130.0)
    assert balance.low_weight(130.0 / math.sqrt(2)) == pytest.approx(0.5)
    assert balance.low_weight(65.0) == 1.0 == balance.low_weight(8.0)


def test_low_pipe_gets_floored_and_boosted_harmonics():
    pure = [1.0, 0, 0, 0, 0, 0, 0.5]
    out = balance.reinforce(pure, 32.7)
    assert out == pytest.approx([1.0, db(-9), db(-13), db(-17), db(-21), db(-25), 0.5])
    rich = balance.reinforce([1.0, 0.9, 0, 0, 0, 0], 32.7)
    assert rich[1] == pytest.approx(0.9 * db(3))
    half = balance.reinforce(pure, 130.0 / math.sqrt(2))
    assert half[1] == pytest.approx(db(-12) * 0.5 * db(1.5))
    assert balance.reinforce(pure, 200.0) == pure


def test_sixteen_foot_flute_has_something_to_be_heard_by():
    amps = harmonic_amplitudes(1, "flute", 36, 32.7, 0, 1.0, 48000, jitter=False)
    assert amps[1] / amps[0] >= db(-9) * 0.999
```

- [ ] **Step 2: Run** `python -m pytest tests/sound/test_synth_balance.py -q`. Expected: FAIL, no `low_weight`.
- [ ] **Step 3: Implement** both, and call `reinforce` in `_shape` after the `harmonic_db` step.
- [ ] **Step 4: Run** `python -m pytest tests/sound -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(sound): fuller harmonics on the lowest synth pipes`

### Task 3: Louder synth pedal

**Files:**
- Modify: `sound/spatial.py`, `sound/core.py` (`_start`), `sound/README.md` (a short paragraph on the three rules), `CLAUDE.md` (the Synthesizer and Placement bullets name `balance.py` and the constant)
- Test: `tests/sound/test_core_placement.py`, `tests/sound/test_core_sampler.py`

**Interfaces:**
- Produces: `spatial.PEDAL_SYNTH_GAIN_DB = 3.0`. The core applies it in `_start` when the key's keyboard is placed as pedal and the pipe has no `mixer_gain` (that is, a synth pipe).

- [ ] **Step 1: Write the failing test** in `test_core_placement.py`

```python
def test_synth_pedal_plays_louder():
    placement = PlacementChanged((
        KeyboardPlacement("L", "center", "bottom", "middle", True),
        PLACEMENT.keyboards[1]))
    core, f = make_core(placement=placement)
    press(core)
    assert f.mixer.gains[("L", 1, 60)] == pytest.approx(DEFAULT_GAIN * 10 ** (3 / 20))
    assert f.mixer.gains[("R", 1, 60)] == DEFAULT_GAIN


def test_no_placement_means_no_pedal_boost():
    core, f = make_core(placement=PlacementChanged(()))
    press(core)
    assert f.mixer.gains[("L", 1, 60)] == DEFAULT_GAIN
```

In `test_core_sampler.py` add `test_sampled_pipes_on_the_pedal_are_not_boosted`: with that file's rig, place keyboard `"GO"` as pedal (`PlacementChanged`), press a loaded sampled key and assert its gain equals the pipe's `mixer_gain` (1.0); with the rig's noise voice drawn, the noise gain is unchanged too.

- [ ] **Step 2: Run** `python -m pytest tests/sound/test_core_placement.py tests/sound/test_core_sampler.py -q`. Expected: only `test_synth_pedal_plays_louder` FAILS.
- [ ] **Step 3: Implement** the constant and the gain in `_start`; write the two doc paragraphs.
- [ ] **Step 4: Run** `python -m pytest -q`. Expected: PASS.
- [ ] **Step 5: Render the result for the owner:** run the listening script `C:/Users/przem/AppData/Local/Temp/claude/s/058145230574/scratchpad/probki.py` from the worktree with its patches off (remove the line that assigns `sp._shape, NativeMixer.note_on`, and render one file `6-wdrozone.wav`). Expected: close to `2-sredni.wav`, pedal between files 4 and 2. If the script is gone, render with `python -m tools.dev.render_synth --type flute --footage 16 --notes 36`.
- [ ] **Step 6: Commit** `feat(sound): synth pedal 3 dB louder`
