# Organ Engine Plan 2: Expression, Tuning and Engine Mode Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

> **Process (mandatory):** read `docs/superpowers/plans/2026-12-15-engine-process.md` first: models, a commit, push and summary after every task, a pull request at the end, short messages.

**Goal:** Swell boxes and tremulants act on the built-in engine's sound, the engine honours a per-profile tuning (A4) and temperament, and each profile chooses Synthesizer / Sampler / Off, replacing the global `SoundSettings.enabled` with a one-time migration.

**Architecture:** Per-keyboard expression runs in the Rust bus (`native/organ_engine/src/bus.rs`, the plan 1 hook): a smoothed swell gain plus a wet/dry state-variable low-pass, and a tremolo LFO that produces the per-frame pitch ratio buffer (`BlockCtx.pitch`) and modulates bus amplitude and tone. Python owns every curve (`sound/expression.py`) and sends plain DSP values with `Engine.set_bus_param`. Tuning is pure Python (`sound/tuning.py`): it changes pipe frequencies, so a tuning change replaces the mixer exactly like a sample-rate change does. The engine mode lives in `OrganState.engine_mode`; `SoundService` starts or stops the engine process from it, and a migration run by `OrganService.__init__` writes `"off"` into existing profiles when the old global switch was off.

**Tech Stack:** Rust (crate `native/organ_engine`, PyO3), Python 3.11+, numpy (engine process only), PySide6, pytest.

**Spec:** `docs/superpowers/specs/2026-12-15-organ-engine-design.md` (Polish): section 3 (swell, tremolo, mode, migration), section 8 (tuning and temperaments), section 10 (Engine tab). Builds on `docs/superpowers/plans/2026-12-15-engine-1-rust-core.md`, "Interfaces for later plans". Plan 1 must be merged first.

## Global Constraints

- Python 3.11+, Windows 10 target. `midi/` and `sound/` stay Qt-free; `sound/` never imports `organizer` or `midi` (spec 11). The app process never imports numpy, numba or `organ_engine` (`tests/test_sound_entry.py`).
- No allocation, deallocation or blocking lock in the Rust render path (spec 11). `tests/no_alloc.rs` covers every new bus parameter.
- Swell: keyboard with `OrganKeyboard.swell_id` is attenuated and low-passed by that swell's effective value; 127 = open (unchanged), 0 ≈ −24 dB and darker; changes smoothed (spec 3).
- Swell before the first value: open (spec 3 proposal, adopted). A swell is "open" until a value arrives in this session.
- Tremolo: the effective `Tremolo.is_enabled` of a keyboard switches computed pitch and amplitude modulation (and slight tone) of all its voices; one default parameter set; no tremulant samples (spec 3).
- Crescendo does not change loudness (spec 3); couplers unchanged; velocity ignored.
- Temperaments: equal, original (sampler only), Werckmeister III, Kirnberger III, Vallotti, quarter-comma meantone; A4 adjustable, default 440.0 Hz, range 380.0–480.0 (`organizer/models/engine_options.py`) (spec 8).
- Only reference pitch and temperament are corrected; individual pipe deviations stay (spec 8). For synth pipes there are no deviations yet; plan 7 adds deliberate ones and they must survive tuning.
- Mode, A4 and temperament are stored in the profile; a profile without them = Synthesizer, 440 Hz, equal, except "Off" when the old global `enabled` was false (one-time migration); profile format version rises (spec 3).
- Mode change releases every sound and the memory of the previous mode (spec 3). Sampler stays unselectable until plan 4.
- All dialogs through `BaseDialog`; no hard-coded colours (spec 10, CLAUDE.md).
- Known failures on the base commit (from plan 1): `tests/test_engine_benchmark.py::test_no_loss_at_1000_msgs_per_second_mixed`, `tests/test_engine_benchmark.py::test_keyboard_path_p99_under_2ms`, `tests/test_theme_integration.py::test_full_window_builds_with_stylesheet_applied`. Every task's gate is "no failures except these three". This plan adds no tab.

## Review Focus

1. A swell saved at 0 (pedal closed last session), a new profile, or a pedal whose first message equals the stored value: the keyboard sounds open until a value arrives, and a value equal to the stored one still counts as arrived. Pinned by Task 4 `test_value_received_is_set_even_when_the_value_is_unchanged` and Task 5 `test_swell_is_open_until_a_value_arrives`.
2. The A4 spin box scrolled quickly while keys are held: one rebuild after the edits settle, held notes restart once, the old mixer's sources are freed. Pinned by Task 6 `test_tuning_edits_are_debounced` and Task 3 `test_tuning_change_closes_the_old_mixer_and_restarts_held_notes`.
3. Switching between a profile in Off and one in Synthesizer (and loading a profile that says `"sampler"` before plan 4): the process stops or starts accordingly, never two processes, and "work without Hauptwerk" follows the mode. Pinned by Task 5 `test_profile_switch_applies_the_mode` and `test_sampler_profile_is_off_until_the_sampler_exists`.
4. The migration meets a second run, a crash half-way, an unreadable profile, or a profile with an explicit mode: it never overwrites a stored mode, never blocks app start, and reports unreadable files. Pinned by Task 4 `test_migration_is_idempotent`, `test_migration_keeps_an_explicit_mode`, `test_unreadable_profile_is_reported_and_skipped`.
5. A sample-rate change or FullSync while a swell is closed and a tremolo is on: the new mixer gets the same modulation before any note restarts. Pinned by Task 3 `test_new_mixer_reapplies_modulation_before_notes`.

---

## File Structure

Rust (`native/organ_engine/`):

| File | Change |
|---|---|
| `src/svf.rs` | Create: `Svf` (TPT state-variable filter, low-pass and band-pass outputs). Plan 7 reuses it. |
| `src/bus.rs` | Modify: `BusParam` variants 1–8, swell gain/low-pass/wet, tremolo LFO, `prepare` + `pitch` split, `set_sample_rate` |
| `src/engine.rs` | Modify: block flow uses `prepare`/`pitch`; `set_sample_rate` reaches the buses |
| `src/lib.rs`, `src/py.rs` | Modify: `API_VERSION` + 1, `BUS_*` constants, `set_bus_param` accepts 0–8 |
| `tests/modulation.rs` | Create |
| `tests/no_alloc.rs` | Modify: all bus params active |

Python engine side (`sound/`):

| File | Change |
|---|---|
| `voicelib/temperaments.py` | Create if plan 3 has not yet (C1): the one exact table of temperament offsets; `voicelib/__init__.py` too if absent |
| `sound/tuning.py` | Create: `TEMPERAMENT_CENTS` (derived from `voicelib.temperaments`), `Tuning` |
| `sound/frequency.py` | Modify: `pipe_frequency(note, footage, tuning=EQUAL_440)` |
| `sound/expression.py` | Create: swell curve, tremolo defaults |
| `sound/protocol.py` | Modify: `TuningChanged`, `KeyboardModulation`, `ModulationChanged`, `FullSync.tuning/modulation/mode` |
| `sound/native.py` | Modify: `REQUIRED_API_VERSION` + 1 |
| `sound/native_mixer.py` | Modify: `BUS_*` constants, `set_modulation`, bus reset on init |
| `sound/pipes.py`, `sound/voice.py` | Modify: `tuning` parameter |
| `sound/core.py` | Modify: tuning, modulation, `_install_mixer`, `mode` |
| `sound/settings.py` | Modify: remove `enabled`; `read_legacy_enabled`, `drop_legacy_enabled` |

App (`organizer/`):

| File | Change |
|---|---|
| `organizer/models/engine_options.py` | Modify: `SELECTABLE_ENGINE_MODES`, `effective_engine_mode` |
| `organizer/models/organ_objects.py` | Modify: `ControllerObject.value_received` (runtime) |
| `organizer/services/organ_components/sound_options.py` | Create: `SoundOptionsManager` |
| `organizer/services/organ_components/controllers.py` | Modify: mark `value_received` |
| `organizer/services/organ_service.py` | Modify: facade methods, migration call |
| `organizer/services/engine_mode_migration.py` | Create |
| `organizer/services/profile_store.py` | Modify: `VERSION = 3`, `SUPPORTED_VERSIONS = (1, 2, 3)` |
| `organizer/services/sound_service.py` | Modify: mode lifecycle, tuning/modulation sync, `plays_locally` |
| `organizer/ui/panels/engine_panel.py` | Modify: real mode/tuning/temperament controls; enabled checkbox removed |
| `organizer/ui/panels/controllers_panel.py` | Modify: `_sync_controller_values` calls `sound_service.sync_modulation()` |
| `tests/golden/profile_tree.json` | Regenerate (version 3) |
| `CLAUDE.md`, `README.md`, `sound/README.md` | Modify |

---

### Task 1: Tuning and temperaments (pure Python)

**Model:** implementer Sonnet 5.5 (medium); reviewer Sonnet 5.5 (medium). Small pure module whose numbers are given below and pinned by tests.

**Files:**
- Create: `sound/tuning.py`; `voicelib/temperaments.py` (and an empty `voicelib/__init__.py`) unless plan 3 Task 6 already created them
- Modify: `sound/frequency.py`
- Test: `tests/sound/test_tuning.py`

**Interfaces:**
- Shared source (C1): `voicelib/temperaments.py` is dependency-free (standard library only, so `sound/` may import it without breaking the "app never imports numpy" rule) and is the single source of temperament offsets for plans 2 and 3. It exposes `TEMPERAMENTS: dict[str, tuple[float, ...]]` for `"equal"`, `"werckmeister3"`, `"kirnberger3"`, `"vallotti"`, `"meantone4"`: exact cents relative to A (index 9 = 0.0), computed at import from the comma fractions in the fifths tests below (Pythagorean comma `1200*log2(3**12/2**19)`, syntonic comma `1200*log2(81/80)`), never typed in by hand. Whichever of plans 2 and 3 runs first creates it; the other imports it and must not add a second table. The rounded C-relative numbers shown below are for reading only; tests compare after normalising both sides to A.
- Produces (`sound/tuning.py`, numpy-free; `TEMPERAMENT_CENTS = {**voicelib.temperaments.TEMPERAMENTS, "original": (0.0,) * 12}`):

```python
PITCH_CLASSES = 12
# Deviation from equal temperament in cents for pitch classes C, C#, D, ..., B.
TEMPERAMENT_CENTS: dict[str, tuple[float, ...]] = {
    "equal":         (0.0,) * 12,
    "original":      (0.0,) * 12,   # synth pipes: no source temperament; the sampler (plan 4) plays samples uncorrected instead
    "werckmeister3": (0.0, -9.775, -7.820, -5.865, -9.775, -1.955, -11.730, -3.910, -7.820, -11.730, -3.910, -7.820),
    "kirnberger3":   (0.0, -9.775, -6.843, -5.865, -13.686, -1.955, -9.776, -3.422, -7.820, -10.265, -3.910, -11.731),
    "vallotti":      (0.0, -5.865, -3.910, -1.955, -7.820, 1.955, -7.820, -1.955, -3.910, -5.865, 0.0, -9.775),
    "meantone4":     (0.0, -23.951, -6.843, 10.265, -13.686, 3.422, -20.529, -3.422, -27.373, -10.265, 6.843, -17.108),
}
MIN_A4 = 380.0; MAX_A4 = 480.0
@dataclass(frozen=True)
class Tuning:
    a4: float = 440.0
    temperament: str = "equal"
    def __post_init__(self) -> None: ...          # ValueError outside MIN_A4..MAX_A4, unknown temperament, non-finite a4
    def key_cents(self, note: int) -> float: ...  # TEMPERAMENT_CENTS[t][note % 12] - TEMPERAMENT_CENTS[t][9]
    def key_frequency(self, note: int) -> float:  # a4 * 2 ** ((note - 69) / 12) * 2 ** (key_cents(note) / 1200)
    def pipe_frequency(self, note: int, footage: Fraction | None) -> float  # key_frequency(note) * 8 / footage (None or <= 0 -> 8)
EQUAL_440 = Tuning()
```
- Produces (`sound/frequency.py`): `pipe_frequency(note, footage, tuning: Tuning = EQUAL_440) -> float` delegates to `tuning.pipe_frequency`.

Decisions this task pins:
- The temperament is anchored on A: A4 is exactly `a4` in every temperament (`key_cents(69) == 0`). Hauptwerk and most tuners do the same.
- The footage ratio is exact: a 2 2/3' rank on C sounds exactly 3 × the tempered C. Mutations are pure intervals above the tempered key, so a Sesquialtera stays beatless against its 8' (real organs tune mutations pure).
- `"original"` behaves like `"equal"` for synth pipes. The UI keeps it unselectable until the sampler exists (Task 6).

- [ ] **Step 1: Write the failing tests** in `tests/sound/test_tuning.py`

```python
def _from_fifths(fifths_cents: dict[int, float]) -> tuple[float, ...]:
    """Test helper: cents above C per pitch class -> deviation from 100 * pc."""
def test_a4_is_exact_in_every_temperament():          # for t in TEMPERAMENT_CENTS, a4 in (415.0, 440.0, 466.0): key_frequency(69) == a4
def test_equal_temperament_matches_the_old_formula():  # notes 0..127: Tuning().key_frequency(n) == 440 * 2 ** ((n - 69) / 12) (rel 1e-12)
def test_werckmeister_iii_from_its_fifths():
    # C-G-D-A and B-F# narrowed by 1/4 Pythagorean comma (701.955 - 5.865), other fifths pure;
    # derived table, normalised so A = 0, equals TEMPERAMENT_CENTS["werckmeister3"] within 0.002 cents (same normalisation for the other three)
def test_kirnberger_iii_from_its_fifths():   # C-G-D-A-E narrowed by 1/4 syntonic comma (696.578 each), others pure
def test_vallotti_from_its_fifths():         # F-C-G-D-A-E-B narrowed by 1/6 Pythagorean comma (698.045), others pure
def test_meantone_from_its_fifths():         # Eb..G# all 696.578
def test_temperament_offsets_are_relative_to_a():
    t = Tuning(440.0, "meantone4")
    assert t.key_frequency(60) == pytest.approx(440 * 2 ** (-9 / 12) * 2 ** ((0.0 + 10.265) / 1200), rel=1e-9)
def test_mutation_is_a_pure_multiple_of_the_tempered_key():
    t = Tuning(432.0, "werckmeister3")
    assert t.pipe_frequency(60, Fraction(8, 3)) == pytest.approx(3 * t.key_frequency(60), rel=1e-12)
def test_original_equals_equal_for_synth_pipes():
def test_invalid_tuning_raises():             # a4 379.9, 480.1, nan, temperament "x" -> ValueError
def test_frequency_module_delegates():        # sound.frequency.pipe_frequency(60, None) == Tuning().key_frequency(60)
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/sound/test_tuning.py -v`
Expected: FAIL with `ModuleNotFoundError: sound.tuning`.

- [ ] **Step 3: Implement** `sound/tuning.py` and the `sound/frequency.py` delegation.

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `python -m pytest tests/sound -q`
Expected: all pass (existing frequency/voice tests unchanged).

- [ ] **Step 5: Commit**

```bash
git add sound/tuning.py sound/frequency.py tests/sound/test_tuning.py
git commit -m "feat(sound): tuning reference and historical temperaments"
```

---

### Task 2: Bus modulation in Rust (swell and tremolo)

**Model:** implementer Sonnet 5.5 (medium); reviewer Sonnet 5.5 (medium). Audio-thread DSP with smoothing and a borrow-shape change in the render loop; contained, but a mistake is a click or an allocation.

**Files:**
- Create: `native/organ_engine/src/svf.rs`, `native/organ_engine/tests/modulation.rs`
- Modify: `native/organ_engine/src/bus.rs`, `src/engine.rs`, `src/lib.rs`, `src/py.rs`, `tests/no_alloc.rs`
- Modify: `sound/native.py` (`REQUIRED_API_VERSION` + 1)
- Test: `tests/sound/test_native_engine.py` (constants)

**Interfaces:**
- Consumes: plan 1 `Bus`, `BusParam::Gain`, `Engine::set_bus_param`, `BlockCtx.pitch`, `BLOCK`, `MAX_BUSES`.
- Produces (`svf.rs`):

```rust
/// Topology-preserving SVF (Zavalishin / Cytomic): per sample
/// v3 = x - ic2; v1 = a1*ic1 + a2*v3; v2 = ic2 + a2*ic1 + a3*v3; ic1 = 2*v1 - ic1; ic2 = 2*v2 - ic2;
/// low = v2, band = v1. g = tan(pi * fc / sr), k = 1 / q, a1 = 1 / (1 + g*(g + k)), a2 = g*a1, a3 = g*a2.
#[derive(Clone, Copy, Default)] pub struct SvfCoefs { pub a1: f32, pub a2: f32, pub a3: f32 }
impl SvfCoefs { pub fn new(fc: f32, q: f32, sample_rate: f32) -> SvfCoefs }  // fc clamped to [10, 0.49 * sr]
#[derive(Clone, Copy, Default)] pub struct Svf { pub ic1: f32, pub ic2: f32 }
impl Svf { pub fn low(&mut self, c: &SvfCoefs, x: f32) -> f32; pub fn band(&mut self, c: &SvfCoefs, x: f32) -> f32; pub fn reset(&mut self) }
```
- Produces (`bus.rs`):

```rust
#[repr(u32)] pub enum BusParam {
    Gain = 0,            // plan 1, linear 0..=4
    SwellGain = 1,       // linear 0..=1
    SwellCutoff = 2,     // Hz, clamped 20..=0.49*sr
    SwellWet = 3,        // 0..=1, mix of the low-pass into the bus (0 = bypass)
    TremoloOn = 4,       // >= 0.5 = on
    TremoloRate = 5,     // Hz, 0.5..=15
    TremoloPitch = 6,    // peak deviation in cents, 0..=100
    TremoloAmp = 7,      // peak amplitude deviation, 0..=0.9
    TremoloTone = 8,     // 0..=1, depth of the tremolo tone dip
}
impl BusParam { pub fn from_index(i: u32) -> Option<BusParam> }
impl Bus {
    pub fn new(sample_rate: f32) -> Bus;
    pub fn set_param(&mut self, param: BusParam, value: f32);   // non-finite values ignored; clamped to the ranges above
    pub fn set_sample_rate(&mut self, sample_rate: f32);        // recomputes every coefficient; keeps filter state
    pub fn prepare(&mut self, frames: usize);                   // advances the tremolo LFO and fills the pitch buffer
    pub fn pitch(&self, frames: usize) -> Option<&[f32]>;       // None while tremolo depth is 0 and not ramping
    pub fn process(&mut self, l: &mut [f32], r: &mut [f32]);    // tremolo amp/tone, swell low-pass mix, gain
}
```
- Produces (Python `organ_engine`): `BUS_GAIN = 0`, `BUS_SWELL_GAIN = 1`, `BUS_SWELL_CUTOFF = 2`, `BUS_SWELL_WET = 3`, `BUS_TREMOLO_ON = 4`, `BUS_TREMOLO_RATE = 5`, `BUS_TREMOLO_PITCH = 6`, `BUS_TREMOLO_AMP = 7`, `BUS_TREMOLO_TONE = 8`; `set_bus_param` raises `ValueError` for a param outside 0–8. `API_VERSION` and `sound.native.REQUIRED_API_VERSION` both increase by one from their value when this task starts (plans 4 and 7 bump too, in whatever order they run).

DSP decisions:
- Constants in `bus.rs`: `SWELL_SMOOTH_MS = 30.0` (one-pole time constant for swell gain, cutoff and wet), `TREMOLO_ON_MS = 250.0`, `TREMOLO_OFF_MS = 150.0` (linear depth ramps 0→1 and 1→0), `TREMOLO_TONE_HZ = 2500.0`, `SWELL_Q = 0.5` (no resonance peak), `COEF_CHUNK = 32` frames (SVF coefficients recomputed per chunk from the smoothed cutoff, never per sample).
- Defaults of a new bus: Gain 1, SwellGain 1, SwellCutoff 20000, SwellWet 0, TremoloOn 0, TremoloRate 5.6, TremoloPitch 10, TremoloAmp 0.18, TremoloTone 0.15 (Python overwrites the tremolo values from `sound/expression.py` anyway).
- `process` order on the bus sum: (1) tremolo amplitude `x *= 1 + amp * depth * lfo[i]`; (2) tremolo tone `x += tone * depth * 0.5 * (1 - lfo[i]) * (lp_tone(x) - x)` with a one-pole low-pass at `TREMOLO_TONE_HZ` (darkest at the LFO trough); (3) swell `x += wet * (svf.low(x) - x)` with smoothed cutoff; (4) `x *= gain * swell_gain` with both smoothed (plan 1's 10 ms linear Gain ramp stays as is; swell gain uses the 30 ms one-pole). Left and right have separate filter states and share coefficients.
- Exact bypass: with SwellWet at 0 (after smoothing settles below 1e-6, snap to 0), SwellGain 1, tremolo depth 0, `process` leaves the samples bit-identical to plan 1 (skip the stages, do not multiply by 1.0). The swell filter keeps running on the input while bypassed only if wet > 0; when wet rises from 0 the filter state is reset first, so its first output is the input low-passed from silence. That is inaudible because wet ramps from 0.
- LFO: `lfo[i] = sin(2π φ)`, φ advanced by rate / sr per frame (f64 phase, wrapped). Pitch buffer: `pitch[i] = exp2(pitch_cents * depth * lfo[i] / 1200)`. Pitch and amplitude rise together (wind pressure). When depth reaches 0 after TremoloOn goes off, φ resets to 0, so the next start always begins at the zero crossing.
- The renderer keeps the per-bus pitch buffers inside `Bus` (`[f32; BLOCK]`). Block flow step 3 becomes "for each bus: `prepare(frames)`", and step 4 collects `pitch(frames)` for every bus into a `[Option<&[f32]>; MAX_BUSES]` array before rendering slots (immutable borrows only; workers read them). This replaces plan 1's `prepare(..) -> Option<&[f32]>`, which cannot hold several buses' slices while `process` later needs `&mut`.
- `Engine::set_sample_rate` pushes a command that calls `Bus::set_sample_rate` on every bus.

- [ ] **Step 1: Write the failing tests** in `tests/modulation.rs` (Engine with `threads: 1, seed: 7`, 48 kHz, one sine `TableSource` of 2048 at the stated frequency, gain 0.05, bus 0)

```rust
#[test] fn open_swell_is_a_bit_exact_bypass()          // set SwellGain 1, SwellWet 0, TremoloOn 0 explicitly vs untouched bus: identical samples over 1 s
#[test] fn closed_swell_attenuates_low_notes_24_db()   // 200 Hz sine; SwellGain 10^(-24/20), Cutoff 1500, Wet 1; after 0.3 s: rms ratio to open == -24 dB ± 0.5
#[test] fn closed_swell_darkens_high_notes()           // 5000 Hz sine, same settings: extra attenuation vs the 200 Hz case > 10 dB
#[test] fn swell_changes_are_smoothed()                // step SwellGain 1 -> 0.063 at a block edge: |x[n]-x[n-1]| never exceeds the open signal's own max step + 1e-4; within 1 % of the target level after 150 ms
#[test] fn tremolo_modulates_pitch_at_its_rate()       // 440 Hz; TremoloOn 1; after 0.5 s measure instantaneous frequency from zero crossings over 2 s: peak deviation 10 cents ± 1.5, modulation rate 5.6 Hz ± 0.2
#[test] fn tremolo_modulates_amplitude()               // envelope max/min over 2 s == (1 + 0.18)/(1 - 0.18) ± 5 %
#[test] fn tremolo_ramps_in_and_out_without_clicks()   // on: depth at 50 ms < 0.3 of full (deviation measured); off: after 150 ms + one block, pitch() is None (test hook `engine.debug_bus_pitch_active(0)`) and no sample step larger than the unmodulated signal's max step + 1e-4 at any time
#[test] fn sample_rate_change_keeps_the_cutoff_in_hz() // same closed swell at 96 kHz (source rate halved): 5000 Hz attenuation equal to the 48 kHz case ± 0.5 dB
#[test] fn non_finite_and_unknown_params_are_ignored() // NaN SwellGain: output unchanged; BusParam::from_index(9) is None
#[test] fn table_source_follows_the_pitch_buffer()     // unit test in bus.rs: pitch() buffer with TremoloPitch 100 at lfo peak == exp2(100/1200)
// tests/no_alloc.rs: add render_does_not_allocate_with_swell_and_tremolo: every bus 0..8 with SwellWet 1, TremoloOn 1; 300 instances spread over buses; COUNTING window as plan 1
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `cargo test --manifest-path native/organ_engine/Cargo.toml --test modulation`
Expected: compile errors (`BusParam::SwellGain` not found).

- [ ] **Step 3: Implement** `svf.rs`, the bus changes, the render-loop change, constants and bindings, and the `REQUIRED_API_VERSION` bump. Add to `tests/sound/test_native_engine.py`:

```python
def test_bus_param_constants(native):
    assert [native.BUS_GAIN, native.BUS_SWELL_GAIN, native.BUS_SWELL_CUTOFF, native.BUS_SWELL_WET,
            native.BUS_TREMOLO_ON, native.BUS_TREMOLO_RATE, native.BUS_TREMOLO_PITCH,
            native.BUS_TREMOLO_AMP, native.BUS_TREMOLO_TONE] == list(range(9))
def test_set_bus_param_rejects_unknown_param(native):  # param 9 -> ValueError
```

- [ ] **Step 4: Build and run all crate and engine tests**

Run: `cargo test --release --manifest-path native/organ_engine/Cargo.toml; python tools/build_engine.py; python -m pytest tests/sound -q`
Expected: all pass; `test_installed_build_matches_sources` passes (fresh build).

- [ ] **Step 5: Commit**

```bash
git add native/organ_engine sound/native.py tests/sound/test_native_engine.py
git commit -m "feat(engine): per-keyboard swell low-pass and tremolo on the Rust bus"
```

---

### Task 3: Engine-side Python: protocol, expression curves, mixer and core

**Model:** implementer Sonnet 5.5 (medium); reviewer Sonnet 5.5 (medium). Straightforward code, but the mixer-replacement order decides whether notes survive a tuning or sample-rate change.

**Files:**
- Create: `sound/expression.py`
- Modify: `sound/protocol.py`, `sound/native_mixer.py`, `sound/pipes.py`, `sound/voice.py`, `sound/core.py`, `tests/sound/fakes.py` (`RecordingMixer.set_modulation`, `FakeNativeEngine` keeps recording `set_bus_param`)
- Test: `tests/sound/test_expression.py`, `tests/sound/test_core.py`, `tests/sound/test_native_mixer.py`, `tests/sound/test_native_engine.py` (real engine)

**Interfaces:**
- Consumes: Task 1 `Tuning`, `EQUAL_440`; Task 2 bus constants; plan 1 `NativeMixer`, `SoundEngineCore`.
- Produces (`sound/expression.py`, numpy-free):

```python
SWELL_CLOSED_DB = -24.0
SWELL_CURVE = 2.0              # gain_db = SWELL_CLOSED_DB * (1 - p) ** SWELL_CURVE, p = value / 127
SWELL_CLOSED_CUTOFF_HZ = 1500.0
SWELL_OPEN_CUTOFF_HZ = 20000.0 # cutoff = closed * (open / closed) ** p
@dataclass(frozen=True)
class SwellParams: gain: float; cutoff_hz: float; wet: float
OPEN_SWELL = SwellParams(1.0, SWELL_OPEN_CUTOFF_HZ, 0.0)
def swell_params(value: int | None) -> SwellParams   # None or >= 127 -> OPEN_SWELL; otherwise wet 1.0; value clamped to 0..127
@dataclass(frozen=True)
class TremoloParams: rate_hz: float = 5.6; pitch_cents: float = 10.0; amp_depth: float = 0.18; tone_depth: float = 0.15
DEFAULT_TREMOLO = TremoloParams()
```
These are the values plan 7b may retune by ear; no other module repeats them.
- Produces (`sound/protocol.py`):

```python
@dataclass(frozen=True)
class TuningChanged:
    a4: float
    temperament: str
@dataclass(frozen=True)
class KeyboardModulation:
    keyboard_id: str
    swell: int | None      # effective swell value 0..127; None = open (no swell, inactive, or no value yet)
    tremolo: bool          # effective Tremolo.is_enabled
@dataclass(frozen=True)
class ModulationChanged:
    keyboards: tuple[KeyboardModulation, ...]   # every keyboard, in KeyboardsChanged order
@dataclass(frozen=True)
class FullSync:            # plan 1 fields first, new fields with defaults
    voices: tuple[VoiceAdded, ...]
    keyboards: KeyboardsChanged
    drawn: DrawnState
    tuning: TuningChanged = TuningChanged(440.0, "equal")
    modulation: ModulationChanged = ModulationChanged(())
    mode: str = "synth"    # "synth" only until plan 4; the core stores it in `mode`
```
- Produces (`sound/native_mixer.py`): `BUS_SWELL_GAIN = 1`, `BUS_SWELL_CUTOFF = 2`, `BUS_SWELL_WET = 3`, `BUS_TREMOLO_ON = 4`, `BUS_TREMOLO_RATE = 5`, `BUS_TREMOLO_PITCH = 6`, `BUS_TREMOLO_AMP = 7`, `BUS_TREMOLO_TONE = 8` (mirrors of the Rust values, checked against the native module by a test); `NativeMixer.set_modulation(keyboard_id: str, swell: int | None, tremolo: bool) -> None` (sends SwellGain, SwellCutoff, SwellWet and TremoloOn for `bus_for(keyboard_id)`); `NativeMixer.__init__` additionally resets every bus `0..MAX_BUSES-1` to `BUS_GAIN` 1.0, `OPEN_SWELL` and `DEFAULT_TREMOLO` with TremoloOn 0, because bus state lives in the engine and survives mixer replacement while `bus_for` starts again from bus 0.
- Produces (`sound/pipes.py`): `VirtualPipe(note, footage, sample_rate, params=None, tuning: Tuning = EQUAL_440)`; frequency from `tuning.pipe_frequency`.
- Produces (`sound/voice.py`): `Voice(voice_id, name, voice_type, footage, sample_rate, base_note=60, tuning: Tuning = EQUAL_440)`, `Voice.set_tuning(tuning: Tuning) -> None` (rebuild, like `set_sample_rate`).
- Produces (`sound/core.py`): handlers for `TuningChanged` and `ModulationChanged`; attributes `tuning: Tuning`, `mode: str`; one method `_install_mixer() -> None` used by every mixer replacement (FullSync, new sample rate, new tuning):
  1. `old = self._mixer`; `old.release_all()`; `self._sounding.clear()`; `old.close()` if it has `close`.
  2. `self._mixer = factory(rate, polyphony)`; `set_master`.
  3. Re-apply every stored `KeyboardModulation` with `set_modulation`.
  4. The caller then rebuilds voices if needed and calls `_sync()` (held notes restart on the new mixer).
  A `TuningChanged` equal to the current tuning is a no-op; otherwise `_install_mixer`, `voice.set_tuning` for every voice, `_sync()`. `ModulationChanged` stores the new set and calls `set_modulation` only for keyboards whose entry changed. `_full_sync` applies `msg.tuning` (voices are built with it), `msg.mode`, then keyboards, then `msg.modulation`, then drawn state.

- [ ] **Step 1: Write the failing tests**

```python
# tests/sound/test_expression.py
def test_open_and_missing_values_are_open():      # swell_params(None) == swell_params(127) == OPEN_SWELL
def test_closed_swell_is_minus_24_db_and_dark():  # p = swell_params(0): 20*log10(p.gain) == -24 (abs 1e-9); p.cutoff_hz == 1500; p.wet == 1.0
def test_swell_curve_is_monotonic():              # gain and cutoff strictly increase over 0..126
def test_out_of_range_values_are_clamped():       # -5 -> as 0; 300 -> open
def test_expression_is_numpy_free():              # subprocess: import sound.expression; 'numpy' not in sys.modules
# tests/sound/test_native_mixer.py (FakeNativeEngine)
def test_new_mixer_resets_every_bus():            # 8 buses x 9 params recorded with the defaults above, TremoloOn 0.0
def test_set_modulation_sends_swell_and_tremolo_for_the_keyboard_bus():
    # bus_for("GO") == 0, bus_for("SW") == 1; set_modulation("SW", 0, True) -> calls (1, 1, 10**(-24/20)), (1, 2, 1500.0), (1, 3, 1.0), (1, 4, 1.0)
# tests/sound/test_core.py (RecordingMixer)
def test_tuning_change_closes_the_old_mixer_and_restarts_held_notes():
    # hold note 69 on a principal 8'; TuningChanged(415.0, "equal"): factory.created[-2].closed; new mixer note_on key (kb, v, 69) with pipe.frequency == 415.0
def test_same_tuning_is_a_noop():                 # no new mixer
def test_temperament_reaches_pipe_frequencies():  # TuningChanged(440, "meantone4"): pipe(60).frequency == Tuning(440, "meantone4").key_frequency(60)
def test_modulation_changes_only_send_differences():  # two keyboards; change only SW -> one set_modulation call
def test_new_mixer_reapplies_modulation_before_notes():
    # ModulationChanged(SW swell 0, tremolo on); hold a note; SettingsChanged with a new rate:
    # the new mixer's recorded calls start with set_modulation(...) entries before the first note_on
def test_full_sync_applies_tuning_mode_and_modulation():
    # FullSync(..., TuningChanged(432.0, "vallotti"), ModulationChanged((KeyboardModulation("GO", 64, False),)), "synth")
    # core.tuning == Tuning(432.0, "vallotti"); core.mode == "synth"; set_modulation("GO", 64, False) recorded before drawn-state note starts
# tests/sound/test_native_engine.py (real engine, `native` fixture)
def test_bus_constants_match_the_native_module(native)
def test_closed_swell_is_24_db_quieter_in_the_real_engine(native):
    # NativeMixer + flute 8' note 57 (220 Hz) on keyboard "GO"; rms with set_modulation("GO", 0, False) vs None: -24 dB +- 1
def test_tremolo_reaches_the_real_engine(native):  # set_modulation(.., None, True): zero-crossing frequency deviation > 5 cents within 1 s
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/sound -q`
Expected: the new tests FAIL (`ModuleNotFoundError: sound.expression`, missing handlers).

- [ ] **Step 3: Implement** the modules above. `RecordingMixer` records `("set_modulation", keyboard_id, swell, tremolo)` in the same call list as `note_on`/`note_off` so the ordering test can read it.

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `python tools/build_engine.py; python -m pytest tests/sound -q`
Expected: all pass, none skipped except perf.

- [ ] **Step 5: Commit**

```bash
git add sound tests/sound
git commit -m "feat(sound): tuning, swell and tremolo messages in the engine core"
```

---

### Task 4: Engine mode in the model, migration of the global switch, profile version 3

**Model:** implementer Sonnet 5.5 (medium); reviewer Sonnet 5.5 (medium). It rewrites users' profile files once; it must be idempotent and must never block start-up.

**Files:**
- Create: `organizer/services/engine_mode_migration.py`, `organizer/services/organ_components/sound_options.py`
- Modify: `organizer/models/engine_options.py`, `organizer/models/organ_objects.py` (`ControllerObject.value_received`), `organizer/services/organ_components/controllers.py`, `organizer/services/organ_service.py`, `organizer/services/profile_store.py`, `sound/settings.py` (legacy helpers only; the `enabled` field stays until Task 5), `tests/golden/profile_tree.json`, `tests/test_profiles.py` (version assertions 2 -> 3)
- Test: `tests/test_engine_mode_migration.py`, `tests/test_engine_options.py`, `tests/test_swell_value_received.py`

**Interfaces:**
- Produces (`organizer/models/engine_options.py`): `SELECTABLE_ENGINE_MODES = ("synth", "off")` (plan 4 adds `"sampler"`); `SELECTABLE_TEMPERAMENTS: dict[str, tuple[str, ...]] = {"synth": tuple(t for t in TEMPERAMENTS if t != "original"), "sampler": TEMPERAMENTS, "off": TEMPERAMENTS}`; `effective_engine_mode(mode: str) -> str` (returns `mode` if selectable, else `"off"`).
- Produces (`organ_objects.py`): `ControllerObject.value_received: bool = field(default=False, repr=False, compare=False)`, runtime only, never serialized (check `organizer/models/serialization.py` writes explicit keys; it does).
- Produces (`organ_components/controllers.py`): `set_value` sets `controller.value_received = True` whenever it applies a value (and for every swell it copies a General Swell value to); `update_from_midi` sets `item.value_received = True` for every matching controller before its equality check, so a pedal that sends the stored value still counts.
- Produces (`sound_options.py`, facade methods on `OrganService` with the same names):

```python
class SoundOptionsManager:
    def set_engine_mode(self, mode: str) -> None              # ValueError unless mode in ENGINE_MODES
    def set_tuning(self, a4: float, temperament: str) -> None # ValueError outside MIN/MAX_TUNING_A4 or unknown temperament
```
Both no-op when unchanged; otherwise write the state, `host.save()`, and `host._persist_active_profile()` when a profile is active (the `move_console_keyboard` pattern). Decision: sound options persist into the profile immediately, like the Console order, not only on "Save profile"; they are settings, not registrations.
- Produces (`sound/settings.py`): `read_legacy_enabled(path: Path) -> bool | None` (the raw JSON `"enabled"` value if it is a bool, else `None`; missing/unreadable file -> `None`); `drop_legacy_enabled(path: Path) -> None` (rewrite the file atomically without the key; no-op when absent).
- Produces (`engine_mode_migration.py`):

```python
def migrate_legacy_engine_switch(profile_directory: Path, config_path: Path | None,
                                 sound_settings_path: Path) -> list[str]
```
  Algorithm:
  1. `enabled = read_legacy_enabled(sound_settings_path)`. `None` -> return `[]` (nothing to migrate: fresh install, or already migrated).
  2. If `enabled is False`: for every `*.json` in `profile_directory` that is not a dot-file and not `profile_io.is_related_filename(...)`: read it; skip it unless it is a dict with `profile_id`, `name`, a dict `state` and `version in ProfileStore.SUPPORTED_VERSIONS`; if `"engine_mode"` is not in `state`, set `state["engine_mode"] = "off"`, set `version = max(version, 3)` (never downgrade a file a later plan already raised to 4 or 5) and write it with `profile_io.write_json(ProfileStore(profile_directory), path, data)`. A read or write error appends `f"{path.name}: {exc}"` to the result and continues. Combination and Crescendo files are not touched (they keep version 2, which stays supported).
  3. If `enabled is False` and `config_path` is set: load it with `ConfigStore` (missing file = `{}`); set `data.setdefault("version", 1)`, `devices`/`routes`/`midi_devices` defaults as `OrganService.save` writes them, and `organizer.setdefault("engine_mode", "off")`; save. Errors are reported like step 2.
  4. Only if no error was recorded: `drop_legacy_enabled(sound_settings_path)`. With an error the legacy key stays and the migration runs again next start; step 2 skips profiles that already have a mode, so a rerun is harmless.
  `enabled is True` changes no profile (a profile without the field already means Synthesizer) and only drops the key.
- `OrganService.__init__` calls it first, before `self._store.load()`, when `config_path`'s `ConfigStore.path` is not `None`, with `profile_directory = config_path.parent / "profiles"` and `sound_settings_path = config_path.parent / "sound-engine.json"` (the same path `SoundService.default_store_path` uses). Its errors go to `self._profile_storage_errors` (shown by the existing profile error UI).
- `ProfileStore.VERSION = 3`, `SUPPORTED_VERSIONS = (1, 2, 3)`. Version 3 means "may carry engine options"; profiles saved by this build are unreadable by older builds, which then report "Unsupported profile version" instead of silently dropping the mode.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_engine_mode_migration.py (tmp_path layout: organizer.json, sound-engine.json, profiles/)
def _profile(tmp_path, name, state=None, version=2) -> Path   # writes a minimal valid profile file through ProfileStore.save_profile, then patches version
def test_legacy_off_writes_off_into_profiles_and_bumps_version(tmp_path):
    # sound-engine.json {"enabled": false, ...}; two v2 profiles -> both state["engine_mode"] == "off", version == 3;
    # sound-engine.json no longer has "enabled"; other keys unchanged
def test_legacy_on_changes_no_profile(tmp_path):        # bytes of profile files unchanged; "enabled" dropped
def test_migration_keeps_an_explicit_mode(tmp_path):    # profile state {"engine_mode": "synth"} with legacy off -> still "synth"
def test_migration_is_idempotent(tmp_path):              # run twice -> same bytes after the first run; second returns []
def test_unreadable_profile_is_reported_and_skipped(tmp_path):
    # one profile file "{" -> errors == ["<name>.json: ..."]; the other migrated; "enabled" kept (rerun next start)
def test_related_files_and_last_used_are_untouched(tmp_path)
def test_legacy_off_without_profiles_sets_the_organizer_state(tmp_path):
    # no organizer.json -> created; OrganService(tmp_path / "organizer.json").state.engine_mode == "off"
def test_no_settings_file_is_a_noop(tmp_path)
def test_organ_service_runs_the_migration_before_loading_the_last_profile(tmp_path):
    # last-used profile v2 + legacy off -> OrganService(...).state.engine_mode == "off"
# tests/test_engine_options.py (additions)
def test_effective_mode_turns_unselectable_modes_off():   # effective_engine_mode("sampler") == "off"; "synth" -> "synth"
def test_set_engine_mode_persists_into_the_active_profile(tmp_path):
    # create_profile, set_engine_mode("off") -> ProfileStore.load_profile(...)["state"]["engine_mode"] == "off"; reload service -> "off"
def test_set_tuning_validates_and_persists(tmp_path):      # 379.0 -> ValueError; (432.0, "vallotti") stored
def test_profile_version_is_3(tmp_path):                   # saved profile, last-used and Crescendo/combination files carry 3; v1/v2 files still load
# tests/test_swell_value_received.py
def test_value_received_starts_false_and_is_not_saved(tmp_path)
def test_set_value_marks_value_received(tmp_path)          # incl. the swells a General Swell copies to
def test_value_received_is_set_even_when_the_value_is_unchanged(tmp_path):
    # swell value 0 stored; update_from_midi(device, [0xB0, cc, 0]) -> value_received True, returns []
def test_profile_load_clears_value_received(tmp_path)
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/test_engine_mode_migration.py tests/test_engine_options.py tests/test_swell_value_received.py -v`
Expected: FAIL (`ModuleNotFoundError: organizer.services.engine_mode_migration`, missing attributes).

- [ ] **Step 3: Implement**, update `tests/test_profiles.py` (`VERSION == 3`, saved `"version" == 3`), then regenerate the golden snapshot: `$env:ORGANIZER_UPDATE_GOLDEN=1; python -m pytest tests/test_profile_golden.py; Remove-Item Env:ORGANIZER_UPDATE_GOLDEN`. Check with `git diff tests/golden` that only hashes and sizes changed (the version digit changes file bytes), and say so in the task report.

- [ ] **Step 4: Run the full suite**

Run: `python -m pytest -q`
Expected: only the three known failures.

- [ ] **Step 5: Commit**

```bash
git add organizer sound/settings.py tests
git commit -m "feat: per-profile engine mode and tuning, one-time migration of the global engine switch, profile version 3"
```

---

### Task 5: SoundService follows the profile's mode, tuning and modulation

**Model:** implementer Sonnet 5.5 (medium); reviewer Sonnet 5.5 (medium). Service wiring against fixed messages, but it owns process start/stop across profile switches, which plan 1 just reshaped.

**Files:**
- Modify: `organizer/services/sound_service.py`, `sound/settings.py` (remove `SoundSettings.enabled` and its load/save handling), `organizer/ui/panels/engine_panel.py` (remove the `engine_enabled` checkbox and its wiring only; Task 6 adds the real controls), `tests/test_sound_service.py`, `tests/test_engine_panel.py`, `tests/sound/test_settings.py`, `tests/test_sound_end_to_end.py` (any `SoundSettings(enabled=...)`)
- Test: `tests/test_sound_service.py`

**Interfaces:**
- Consumes: Task 3 messages; Task 4 `effective_engine_mode`, `value_received`, `OrganService.set_engine_mode`; plan 1 `plays_locally`, `_ready`, `AudioConfigChanged`.
- Produces (`SoundService`):
  - `engine_mode -> str` property: `effective_engine_mode(self._organ.state.engine_mode)`.
  - `plays_locally() -> bool`: `self.engine_mode != "off"` and not blocked by `ORGANIZER_DISABLE_SOUND` (blocked = env var set and no injected `process_factory`). Plan 1's `MidiService.set_local_sound` keeps using it; it reads attributes only (engine threads call it).
  - `start()` returns without doing anything when `engine_mode == "off"` (replaces the `enabled` check).
  - `sync_registry()` now means "the profile was replaced or its mode changed": mode `"off"` -> `stop()`; no session -> `start()` (its `Ready` sends the `FullSync`); otherwise, when `_ready`, send `FullSync` as before.
  - `apply_settings(settings)`: the `enabled` branch is gone. Without a session: start unless the status is ERROR and no restart-class field changed (today's retry rule minus `enabled`). With a session: plan 1's `AudioConfigChanged` / `SettingsChanged` rules unchanged.
  - `sync_tuning() -> None`: sends `TuningChanged(state.tuning_a4, state.temperament)` when it differs from the last sent (when `_ready`).
  - `sync_modulation() -> None`: sends `ModulationChanged` built by `_modulation()` when it differs from the last sent (when `_ready`).
  - `_modulation() -> ModulationChanged`: for each keyboard in `state.keyboards` order: `swell = s.value if (s := swell by keyboard.swell_id) is not None and s.active and s.value_received else None`; `tremolo = state.tremolos[kb.object_id].is_enabled` (missing -> False).
  - `sync()` = `sync_structure()` + `sync_drawn()` + `sync_tuning()` + `sync_modulation()` (the 30 ms poll safety net therefore covers all four).
  - `FullSync` carries `tuning`, `modulation` and `mode=self.engine_mode`; `_sent_tuning` / `_sent_modulation` are set with it and cleared on teardown.
  - The constructor adds `organ_service.add_tremolo_listener(lambda _cid: self.sync_modulation())` when the service has it, and `shutdown()` calls the remover.
- Decision: an inactive swell (`active == False`) leaves its keyboard open, i.e. the box has no effect, matching "inactive" elsewhere in the app. (Listed as a question for the user.)

- [ ] **Step 1: Write the failing tests** (existing `Setup` in `tests/test_sound_service.py` gains `mode="synth"` and sets `organ.state.engine_mode`; all `SoundSettings(enabled=...)` uses become mode changes)

```python
def test_off_mode_never_starts_the_process(tmp_path):            # state.engine_mode = "off"; start() -> no process created
def test_profile_switch_applies_the_mode(setup):
    # running; state.engine_mode = "off"; sync_registry() -> stopped, process closed;
    # "synth"; sync_registry() -> one new process, FullSync after Ready; never two live processes
def test_sampler_profile_is_off_until_the_sampler_exists(setup):  # "sampler" -> engine_mode == "off", plays_locally() False
def test_plays_locally_follows_the_mode_and_the_disable_env(tmp_path, monkeypatch)
def test_full_sync_carries_tuning_modulation_and_mode(setup):
    # state.tuning_a4 = 432.0, temperament "vallotti", keyboard with swell (value 40, value_received True) and tremolo on
    # -> FullSync(..., TuningChanged(432.0, "vallotti"), ModulationChanged((KeyboardModulation(id, 40, True),)), "synth")
def test_swell_is_open_until_a_value_arrives(setup):             # value 0, value_received False -> swell None; then True -> 0
def test_inactive_swell_is_open(setup)
def test_tuning_change_sends_tuning_changed_once(setup)          # sync() twice -> one TuningChanged
def test_tremolo_listener_sends_modulation(setup):
    # organ.set_tremolo_enabled(kb, True) -> ModulationChanged sent without calling sync()
def test_general_swell_moves_the_assigned_swell_in_the_engine(setup)
def test_settings_file_no_longer_has_enabled(tmp_path)           # SoundSettingsStore.save(SoundSettings()) JSON has no "enabled"; a legacy file with it still loads
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/test_sound_service.py -v`
Expected: the new tests FAIL.

- [ ] **Step 3: Implement** the service changes, remove `SoundSettings.enabled`, and remove `engine_enabled` from the Engine panel (plan 1 Task 9's "enabled toggle refreshes Generals" goes with it; Task 6 moves that refresh to the mode combo). Update every test that used `enabled`.

- [ ] **Step 4: Run the full suite**

Run: `python -m pytest -q`
Expected: only the three known failures.

- [ ] **Step 5: Commit**

```bash
git add organizer sound tests
git commit -m "feat(sound): engine process follows the profile mode; tuning and modulation sync"
```

---

### Task 6: Engine tab controls and swell hook

**Model:** implementer Sonnet 5.5 (medium); reviewer Sonnet 5.5 (medium). Widget wiring with existing patterns (debounce, signal blocking, themed widgets).

**Files:**
- Modify: `organizer/ui/panels/engine_panel.py`, `organizer/ui/panels/controllers_panel.py`, `tests/test_engine_options.py` (placeholder test), `tests/test_engine_panel.py`
- Test: `tests/test_engine_panel.py`

**Interfaces:**
- Consumes: Task 4 `set_engine_mode`, `set_tuning`, `SELECTABLE_ENGINE_MODES`, `SELECTABLE_TEMPERAMENTS`; Task 5 `sync_registry`, `sync_tuning`, `sync_modulation`, `engine_mode`.
- Produces:
  - `engine_mode` combo enabled; items Synthesizer / Sampler / Off. Items not in `SELECTABLE_ENGINE_MODES` are disabled through the combo's `QStandardItemModel` (`item.setEnabled(False)`) with tooltip "Arrives with the sampler." A stored unselectable mode is still shown as current. Choosing an item calls `organ_service.set_engine_mode(mode)` (through `_perform`), then `sound_service.sync_registry()`, then `_refresh(Panel.GENERALS, Panel.ENGINE)` (register availability depends on `plays_locally`).
  - `engine_temperament` combo enabled; items not in `SELECTABLE_TEMPERAMENTS[state.engine_mode]` are disabled the same way (tooltip "Only for sampled voices."). A change calls `organ_service.set_tuning(current_a4, temperament)` then `sound_service.sync_tuning()` immediately.
  - `engine_tuning` spin box enabled; `valueChanged` restarts `_engine_tuning_debounce` (single-shot, `ENGINE_DEBOUNCE_MS`), whose timeout calls `set_tuning(value, temperament)` + `sync_tuning()`. `_render_engine` flushes a pending tuning edit first, like `_engine_flush`.
  - `engine_sample_bits` stays disabled with its tooltip (plan 4).
  - Status text: when `sound_service.engine_mode == "off"` the status label reads "Off for this profile".
  - `_render_engine_placeholders` is renamed `_render_engine_profile_options`; it syncs the three controls from `organ_service.state` with signals blocked.
  - `ControllersPanel._sync_controller_values` ends with `self.sound_service.sync_modulation()` (every swell value path - slider, MIDI input, engine-applied - goes through it).

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_engine_panel.py
def test_mode_combo_is_enabled_and_sampler_is_disabled(main_window)
def test_choosing_off_stops_the_engine_and_refreshes_generals(main_window):  # state "off", sync_registry called, the render_stats count for Panel.GENERALS grew
def test_stored_sampler_mode_is_shown_but_not_selectable(main_window)
def test_original_temperament_is_disabled_in_synth_mode(main_window)
def test_temperament_change_applies_immediately(main_window)                # state.temperament, sync_tuning called (spy on the service)
def test_tuning_edits_are_debounced(main_window, monkeypatch):
    # spy on organ_service.set_tuning; setValue 441, 442, 443 -> no call yet;
    # _engine_tuning_debounce.timeout.emit() -> exactly one call set_tuning(443.0, "equal")
def test_profile_load_resyncs_the_controls(main_window)
def test_swell_slider_sends_modulation(main_window)                         # moving a swell value -> sound_service.sync_modulation called
# tests/test_engine_options.py: test_placeholders_are_visible_but_disabled now checks only engine_sample_bits,
# create_from_samples_button and import_library_button
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/test_engine_panel.py tests/test_engine_options.py -v`
Expected: the new tests FAIL.

- [ ] **Step 3: Implement** the panel changes.

- [ ] **Step 4: Run the full suite**

Run: `python -m pytest -q`
Expected: only the three known failures.

- [ ] **Step 5: Commit**

```bash
git add organizer tests
git commit -m "feat(ui): engine mode, tuning and temperament controls"
```

---

### Task 7: Documentation

**Model:** implementer Haiku 5.5; reviewer Sonnet 5.5 (medium). Text only; the reviewer checks names against the code.

**Files:**
- Modify: `CLAUDE.md`, `README.md`, `sound/README.md`

- [ ] **Step 1: Update the docs.** `CLAUDE.md`: in the `sound/` section add `sound/tuning.py` (`Tuning`, A anchored, pure mutations), `sound/expression.py` (swell curve, tremolo defaults), the new protocol messages, `_install_mixer`, bus params 1–8; in the sound service paragraph replace `SoundSettings.enabled` with `OrganState.engine_mode` / `effective_engine_mode` / `SELECTABLE_ENGINE_MODES`, `sync_registry` start/stop semantics, `sync_tuning`, `sync_modulation`, `value_received` (swell open until a value arrives; inactive swell open); in the profile section `ProfileStore.VERSION = 3` and `engine_mode_migration`. `README.md`: Engine tab (mode, A4, temperament; Sampler coming), swell and tremolo now act on the built-in sound. `sound/README.md`: tuning and expression modules.

- [ ] **Step 2: Verify names**

Run: `git grep -n "SoundSettings.enabled\|engine-enabled\|engine_enabled" -- . ':!docs'`
Expected: no output.

- [ ] **Step 3: Commit**

```bash
git add CLAUDE.md README.md sound/README.md
git commit -m "docs: expression, tuning and per-profile engine mode"
```

---

## Execution models

See `2026-12-15-engine-process.md`. Controller and per-task: Sonnet 5.5 / Haiku 5.5 as above. Final whole-branch review: Opus 5.5, high effort, writes no code. Look specifically for: allocation or per-sample `tan` in `bus.rs`; the bypass being bit-exact; the mixer-replacement order in `_install_mixer`; the migration never overwriting a stored mode and never raising out of `OrganService.__init__`; two engine processes after quick profile switches.

---

## Interfaces for later plans

- **Tuning (plans 4, 7):** `sound.tuning.Tuning(a4, temperament)`, `key_frequency(note)`, `key_cents(note)`, `pipe_frequency(note, footage)`, `TEMPERAMENT_CENTS`. The core holds the current one in `SoundEngineCore.tuning` and passes it to every `Voice`. A tuning change replaces the mixer (`_install_mixer`), so sources built for the old tuning are freed and held notes restart. Plan 4 implements `"original"` (no correction except the A difference) and source temperament correction on top of `key_cents`; plan 7 keeps per-pipe detune as an offset on top of `pipe_frequency`.
- **Engine mode (plan 4):** add `"sampler"` to `SELECTABLE_ENGINE_MODES`; `FullSync.mode` already carries it and `SoundEngineCore.mode` stores it. A mode switch goes through `SoundService.sync_registry()` (FullSync replaces the mixer, which frees the previous mode's sources). Enable `"original"` via `SELECTABLE_TEMPERAMENTS["sampler"]` (already set) and `engine_sample_bits`.
- **Mixer replacement:** every replacement goes through `SoundEngineCore._install_mixer()`, and it is the only place that rebuilds the mixer (no other code path may construct or close a mixer); plan 7 extends it to resend synth parameter blocks after modulation. Closing the old mixer frees every source it uploaded, so a tuning or sample-rate change would drop all loaded samples (C6): plan 4's `SourceRef` (sources owned by the sample bank, not the mixer) keeps them, and plan 4 keeps `test_tuning_change_shifts_pitch_without_reloading`.
- **Bus parameters:** `BUS_SWELL_*`, `BUS_TREMOLO_*` (1–8). Plan 5 can set per-keyboard tremolo rate/depth from the Hauptwerk definition by adding optional fields to `KeyboardModulation` and sending `BUS_TREMOLO_RATE/PITCH/AMP` in `NativeMixer.set_modulation`. Keep `KeyboardModulation` fields defaulted and built by keyword, and keep `NativeMixer.set_modulation` / `RecordingMixer.set_modulation` tolerant of extra keyword arguments (C11, C17), so plan 5's `tremolo_rate_hz` needs no change here.
- **API version:** tests compare `organ_engine.API_VERSION == sound.native.REQUIRED_API_VERSION`, never a literal (C8).
- **Filters:** `svf.rs` (`SvfCoefs`, `Svf`) is shared DSP for plan 7's noise and chiff band-pass.
- **Curves to tune by ear (plan 7b):** only `sound/expression.py` constants and the Rust constants `SWELL_SMOOTH_MS`, `TREMOLO_ON_MS`, `TREMOLO_OFF_MS`, `TREMOLO_TONE_HZ`, `SWELL_Q`.
