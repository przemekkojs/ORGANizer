# Organ Engine Plan 7: Synthesizer and Voice Editor Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

> **Process (mandatory):** read `docs/superpowers/plans/2026-12-15-engine-process.md` first: models, a commit, push and summary after every task, a pull request at the end, short messages.

**Goal:** Replace today's single static wavetable per pipe with a hybrid additive/wavetable pipe model: four band tables per pipe, each with its own envelope, plus wind noise, chiff, slow drift, stereo placement and deterministic per-pipe variation. Five voice models (principal, string, flute, mixture, reed) get a per-voice "Parameters" editor whose changes are heard at once, also on held notes. An offline WAV renderer supports voicing by ear (plan 7b).

**Architecture:** Python (engine process) builds each pipe once: four band-limited tables of 2048 samples (harmonics 1 | 2–4 | 5–10 | 11–32) and a static vector of 23 per-pipe constants (type voicing × pitch scaling × deterministic jitter). Rust renders it as a new `SynthSource`: one shared phase accumulator, four linearly interpolated table reads, per-band one-pole envelopes with attack overshoot, band-passed noise and chiff, drift and panning. Everything the user can change lives in a per-voice **live parameter block** (12 floats) in a new engine-wide `ParamTable`. The table is written by a ring command and glided per block on the audio thread, and every `SynthSource` reads it at render time. That gives live changes on held notes without rebuilding sources. Changing type, footage or mixture chorus count rebuilds the voice's sources (held notes restart).

**Tech Stack:** Rust (crate `native/organ_engine`, PyO3), Python 3.11+, numpy (engine process only), PySide6, pytest.

**Spec:** `docs/superpowers/specs/2026-12-15-organ-engine-design.md` (Polish), section 9 (synthesizer), sections 3, 10 and 11. Builds on plan 1 ("Interfaces for later plans", `docs/superpowers/plans/2026-12-15-engine-1-rust-core.md`) and plan 2 (`docs/superpowers/plans/2026-12-15-engine-2-expression.md`: `Tuning`, `_install_mixer`, `svf.rs`, bus pitch buffers). Both must be merged first.

## Global Constraints

- Python 3.11+, Windows 10. `sound/` is Qt-free and never imports `organizer`/`midi`. The app process never imports numpy, numba or `organ_engine`. Therefore `sound/synth/params.py`, `sound/synth/voicing.py`, `sound/synth/mixture.py` and `sound/synth/layout.py` are numpy-free (the app's dialog and model import them); only `sound/synth/pipe.py` uses numpy.
- No allocation, deallocation or blocking lock in the Rust render path; no per-sample `exp`/`pow`/`tan`/`sin` in `SynthSource` (per block or per 16-frame chunk only) (spec 11).
- Models: principal, string, flute, mixture, reed. Parameters: aggression (attack, chiff, sharpness), brightness (upper harmonic share), width (stereo spread, slight detune, undulation), volume. Advanced: noise, attack and release times, bass-treble timbre progression, mixture chorus count. "Restore defaults" (spec 9).
- Pipes are separate entities computed from parameters for a1 = 440 Hz by scaling, with deterministic spread: the same key always sounds the same (spec 9).
- Up to 32 harmonics, no aliasing (limit at Nyquist) (spec 9).
- Mixtures: several pipes per key with breaks, composition depending on footage. Each sounding pipe is one polyphony unit (spec 3, 9).
- Parameter changes are heard immediately, also on held notes; stored in the profile (spec 9).
- Final stage: a tool rendering WAV samples of every model for listening and voicing with the user (spec 9); the voicing itself is plan 7b.
- Tuning: pipe frequency = `Tuning.pipe_frequency(note, footage)` (plan 2) times the pipe's own deliberate detune; individual deviations survive tuning (spec 8).
- Every boundary change bumps `API_VERSION` and `sound.native.REQUIRED_API_VERSION` by one from their value when the task starts.
- All dialogs through `BaseDialog`; theme roles only, no hard-coded colours; no `QMessageBox`/`QInputDialog`.
- Known failures (plan 1): `test_no_loss_at_1000_msgs_per_second_mixed`, `test_keyboard_path_p99_under_2ms`, `test_full_window_builds_with_stylesheet_applied`. Every task's gate is "no failures except these three".

## Review Focus

1. Dragging a slider in the Parameters dialog while a chord is held: the sound changes smoothly, with no zipper noise, clicks or re-attacks, and the GUI does not stall. Pinned by Task 1 `glided_block_changes_have_no_steps`, Task 4 `test_param_only_change_updates_the_block_without_restarting` and Task 6 `test_slider_drag_sends_live_changes`.
2. Top notes of high ranks (2', 1', mixture ranks, at 44.1 kHz) with tremolo and width at maximum: no harmonic above Nyquist even at the largest pitch excursion. Pinned by Task 3 `test_no_harmonic_reaches_nyquist_with_modulation_headroom`.
3. Full-organ tutti on first touch (mixtures IV-VI plus 20 voices, keys never played before): the first chord is not delayed by table building. Pinned by Task 4 `test_drawn_voices_are_prewarmed_in_idle_time` and `test_idle_never_exceeds_its_budget`.
4. Changing a voice's type, footage or chorus count (or removing the voice) many times in a session: memory does not grow, because old sources are removed. Pinned by Task 4 `test_rebuild_removes_the_voice_sources` and `test_voice_removed_frees_its_sources`.
5. A profile from before this plan (no `"synth"` key), or a hand-edited one with out-of-range or unknown parameters: it loads with defaults or clamped values and the editor opens. Pinned by Task 5 `test_invalid_synth_params_are_cleaned_on_load` and Task 3 `test_clean_params`.

---

## File Structure

Rust (`native/organ_engine/`):

| File | Change |
|---|---|
| `src/params.rs` | Create: `ParamTable` (live parameter blocks with glide) |
| `src/source.rs` | Modify: `VoiceState.aux: [f32; 16]`; `BlockCtx.params: &ParamTable` |
| `src/command.rs`, `src/engine.rs` | Modify: `Command::SetParams`, `Engine::set_param_block`, table advance per sub-block |
| `src/synth.rs` | Create: `SynthSource` and layout constants |
| `src/lib.rs`, `src/py.rs` | Modify: constants, `set_param_block`, `add_synth`, `API_VERSION` + 1 per task |
| `tests/params.rs`, `tests/synth.rs`, `tests/no_alloc.rs`, `tests/parallel.rs` | Create / extend |

Python engine side (`sound/`):

| File | Change |
|---|---|
| `sound/synth/__init__.py` | Create (empty) |
| `sound/synth/layout.py` | Create: static and live vector indices (numpy-free) |
| `sound/synth/voicing.py` | Create: per-type voicing constants and spectra (numpy-free); the file plan 7b edits |
| `sound/synth/params.py` | Create: user parameter specs, `clean_params`, `live_block` (numpy-free) |
| `sound/synth/mixture.py` | Create: composition and breaks (numpy-free) |
| `sound/synth/variation.py` | Create: deterministic per-pipe random source (numpy-free) |
| `sound/synth/pipe.py` | Create: `SynthData`, `build_pipe_data`, `SynthPipe` (numpy) |
| `sound/sources.py`, `sound/native_mixer.py` | Modify: `SynthData` uploader, `prepare`, `remove_sources`, `set_param_block` |
| `sound/voice.py`, `sound/core.py`, `sound/protocol.py`, `sound/process.py` | Modify: synth pipes, live blocks, prewarm idle, `synth` field |
| `sound/pipes.py` | Unchanged: the old single-table pipes stay as the renderer's `--legacy` A/B reference and for plan 1 tests |

App and tools:

| File | Change |
|---|---|
| `organizer/models/organ_objects.py` | Modify: `Voice.synth: dict[str, float]` (persisted as `"synth"` when non-empty) |
| `organizer/services/organ_components/voices.py`, `organizer/services/organ_service.py` | Modify: `set_voice_synth` |
| `organizer/services/sound_service.py` | Modify: `synth` in voice messages |
| `organizer/ui/dialogs/synth_params_dialog.py` | Create: `SynthParamsDialog(BaseDialog)` |
| `organizer/ui/panels/voices_panel.py`, `organizer/ui/main_window.py` | Modify: register context menu |
| `tools/render_synth.py` | Create: offline WAV renderer |
| `tests/sound/test_synth_perf.py` | Create (gated by `ORGANIZER_PERF=1`) |
| `CLAUDE.md`, `README.md`, `sound/README.md` | Modify |

---

## Synthesis design (all tasks implement this; values are the starting voicing that plan 7b refines)

### Pipe = four band tables + static vector

- Harmonic bands: B0 = {1}, B1 = {2, 3, 4}, B2 = {5..10}, B3 = {11..32}. `SYNTH_BANDS = 4`, `SYNTH_TABLE_LEN = 2048`, `MAX_HARMONIC = 32`.
- All four tables share one phase (cycles, f64) and one step; at each sample one index/fraction is computed and each table is read with linear interpolation (`a + (b - a) * frac`, wrap by mask), as plan 1's `TableSource` does. With 2048 samples and at most 32 harmonics, the interpolation images lie at least 66 dB below the harmonic that causes them.
- Anti-aliasing at build time: `HEADROOM_CENTS = 25` covers tremolo (≤ 10 cents by default, 100 at most; above 25 the top harmonics may be cut by the taper, never alias), detune and drift. For harmonic `n` with `fn = n * f0 * 2 ** (HEADROOM_CENTS / 1200)`, the weight is `w = 1` when `fn <= 0.38 * sr`, `w = 0.5 * (1 + cos(pi * (fn - 0.38 * sr) / (0.07 * sr)))` up to `0.45 * sr`, and `w = 0` above. A pipe whose fundamental has `w == 0` is inaudible (no layer). The taper makes timbre change gradually up the keyboard instead of losing a harmonic abruptly at one key.
- Spectrum: `a_n = voicing.spectrum(type, n, f0) * 10 ** (j_n / 20) * w_n`, where `j_n` is per-pipe jitter (uniform ±`HARMONIC_JITTER_DB` = 0.8 dB) and the phases `phi_n` are uniform in [0, 2π) per pipe. Each band table is `sum over its n of a_n * sin(n * theta + phi_n)`, built with one `numpy.fft.irfft` over a `(4, 1025)` complex array (bin `n` = `-0.5j * 2048 * a_n * exp(1j * phi_n)`).
- Level: the tables are scaled so that the steady RMS at neutral live parameters equals `TARGET_RMS * voicing.level * rank_gain`, with `TARGET_RMS = 0.9 / sqrt(2)` (today's sine level). `DEFAULT_GAIN` (0.05) still applies at `start`.

### Static vector (`sound/synth/layout.py`, mirrored in `synth.rs`; `STATIC_LEN = 23`)

| Index | Name | Value (built per pipe) |
|---|---|---|
| 0–3 | `S_TAU0..3` | attack time constant per band, s: `voicing.tau_ms[b] / 1000 * pitch_scale(f0, 0.5) * jitter(±12 %)` |
| 4–7 | `S_OVER0..3` | attack overshoot per band: `voicing.overshoot[b] * jitter(±15 %)` |
| 8 | `S_OVER_TAU` | overshoot decay, s: `voicing.overshoot_ms / 1000 * pitch_scale(f0, 0.5)` |
| 9 | `S_REL_TAU` | release time constant, s: `voicing.release_ms / 1000 * pitch_scale(f0, 0.3)` |
| 10 | `S_CHIFF_GAIN` | `voicing.chiff_gain * TARGET_RMS * level * jitter(±20 %)` |
| 11 | `S_CHIFF_FREQ` | `min(0.4 * sr, f0 * voicing.chiff_harmonic * jitter(±5 %))` |
| 12 | `S_CHIFF_Q` | `voicing.chiff_q` |
| 13 | `S_CHIFF_TAU` | `voicing.chiff_ms / 1000 * pitch_scale(f0, 0.3)` |
| 14 | `S_NOISE_GAIN` | `voicing.noise_gain * TARGET_RMS * level * jitter(±15 %)` |
| 15 | `S_NOISE_FREQ` | `clamp(f0 * voicing.noise_harmonic, 200, 0.4 * sr)` |
| 16 | `S_NOISE_Q` | `voicing.noise_q` |
| 17 | `S_PAN` | `side * voicing.pan_spread * (0.4 + 0.6 * u) * min(1, max(0, (note - 24) / 36))`, `side = +1` for even notes (C side), `-1` for odd (C# side) |
| 18 | `S_DETUNE` | cents at default width: `voicing.detune_cents * uniform(-1, 1)` |
| 19 | `S_DRIFT_RATE` | Hz: `uniform(*voicing.drift_rate_hz)` |
| 20 | `S_DRIFT_PITCH` | cents at default width: `voicing.drift_cents` |
| 21 | `S_DRIFT_AMP` | fraction at default width: `voicing.drift_amp` |
| 22 | `S_OCTAVE_POS` | `(note - 60) / 12` (key, not rank pitch) |

`pitch_scale(f0, e) = clamp((261.63 / f0) ** e, 0.4, 3.0)` (bass pipes speak and die more slowly). `jitter(±x)` = `1 + x * uniform(-1, 1)`.

### Live block (`LIVE_LEN = 12`, one block per voice, block index = voice id)

| Index | Name | Mapping from user parameters (`sound/synth/params.py`) |
|---|---|---|
| 0 | `L_VOLUME` | `10 ** (volume_db / 20)` |
| 1–4 | `L_BAND0..3` | `10 ** (db_b / 20) * c`; `t = 2 * (brightness - 0.5)`, `s = 2 * (aggression - 0.5)`; `db_b = b * t * BRIGHT_DB_PER_BAND` (5.0) plus `s * SHARP_DB` (3.0) for b = 3 and `0.5 * s * SHARP_DB` for b = 2; `c = sqrt(sum E_b / sum E_b * g_b**2)` with `E_b = voicing.band_energy(type)` (loudness kept constant) |
| 5 | `L_TREBLE_DB` | `progression * TREBLE_DB_PER_OCTAVE` (3.0): extra dB per band step per octave above c1 |
| 6 | `L_ATTACK` | `2 ** (-s) * attack` (advanced multiplier 0.25..4) |
| 7 | `L_OVERSHOOT` | `1 + 0.8 * s` |
| 8 | `L_CHIFF` | `(1 + s) ** 2` |
| 9 | `L_NOISE` | `(2 * noise) ** 2` |
| 10 | `L_RELEASE` | `release` (advanced multiplier 0.25..4) |
| 11 | `L_WIDTH` | `2 * width` (1.0 = the static values as built) |

Neutral parameters give `L_BAND* = 1`, every multiplier 1 and `L_WIDTH = 1`.

### Render algorithm (`SynthSource::render`, per call of `n = ctx.frames` frames)

Per block (once):
- From `ctx.params` read `(prev, cur)` for each live value. Volume, band gains and width are linearly interpolated per sample from `prev` to `cur`; the multipliers use `cur`.
- `G_b(prev/cur) = L_BAND_b * L_VOLUME * 10 ** (b * L_TREBLE_DB * S_OCTAVE_POS / 20)` (3 `powf` per block).
- Envelope coefficients per sample: attack `k_b = 1 - exp(-1 / (S_TAU_b * L_ATTACK * sr))`; release `r_b = 1 - exp(-1 / (S_REL_TAU * L_RELEASE * (1 - 0.15 * b) * sr))`; overshoot decay `od = exp(-1 / (S_OVER_TAU * L_ATTACK * sr))`; chiff decay `cd = exp(-1 / (S_CHIFF_TAU * sr))`.
- Gains: `noise_g = S_NOISE_GAIN * L_NOISE`, `chiff_g = S_CHIFF_GAIN * L_CHIFF`; the SVF coefficients for noise and chiff are precomputed in `SynthSource::new` (they depend only on static values and the source's sample rate).

Per 16-frame chunk: drift phase `dphi += S_DRIFT_RATE * 16 / sr`; `ds = sin(2π dphi)`; `W` = interpolated width; `step_factor = exp2((S_DETUNE * W + S_DRIFT_PITCH * W * ds) / 1200)`; `amp_drift = 1 + S_DRIFT_AMP * W * ds`; pan `p = clamp(S_PAN * W, -1, 1)`, `pl = min(1, 1 - p)`, `pr = min(1, 1 + p)` (plan 1's pan law).

Per sample:
```
i, frac from pos; x = 0
d *= od  (attack phase only)
for b in 0..4:
    target = released ? 0 : 1 + S_OVER_b * L_OVERSHOOT * d
    e_b += (target - e_b) * (released ? r_b : k_b)
    x += G_b(interp) * e_b * lerp(table_b, i, frac)
if noise_g > 1e-6: x += svf_noise.band(white()) * noise_g * min(e_0, 1)
if chiff active:  x += svf_chiff.band(white()) * chiff_g * c; c *= cd; (inactive once c * chiff_g < 1e-6)
x *= amp_drift
l = x * pl; r = x * pr
pos += v.rate * step_factor * (ctx.pitch ? pitch[i] : 1); wrap pos to [0, 1)
```
`white()` is xorshift32 on `aux_i[0]` (seeded at `start` from the static seed bits and `random`), mapped to [-1, 1). At `start`: `pos = random`, `e_b = 0`, `d = 1`, `c = 1` (chiff fires at the attack), drift phase = `random`. `release()` sets `released` and `d = 0`. The instance ends (return `n_done < frames`) after a sample where `released` and `max(e_b) < 1e-4` and the chiff is inactive. `release_mode()` = `Source`; `attack_ms()` = 0 (the source shapes its own attack from `e_b = 0`). Plan 1's engine still applies the steal fade, start gain and bus.

Per-instance state (`VoiceState`): `aux[0..4]` = `e_b`, `aux[4]` = `d`, `aux[5]` = `c`, `aux[6..8]` = chiff SVF, `aux[8..10]` = noise SVF, `aux[10]` = drift phase, `aux[11]` = flags as f32 bits (chiff active); `aux_i[0]` = RNG. `aux` grows from 8 to 16 floats (plan 1 allows it; `API_VERSION` + 1).

CPU budget: about 45 flops per sample per instance with noise on (4 table reads, 4 envelope updates, 1 SVF, pan), about 30 without. Target: 1000 synth instances at 48 kHz / 512 frames on 8 cores with p99 render time below 50 % of the period (Task 7 perf test). Plan 1's target of 2000 table instances is unchanged.

### Type voicings (`sound/synth/voicing.py`, `TypeVoicing` frozen dataclass, `VOICINGS: dict[str, TypeVoicing]`)

| Field | principal | flute | string | reed | mixture (per rank) |
|---|---|---|---|---|---|
| `level` | 1.0 | 0.85 | 0.55 | 1.1 | 0.9 (whole mixture) |
| `spectrum(n, f0)` | `n**-1.15`, ×1.25 at n=2, ×1.1 at n=3 | n=1: 1, n=2: 0.10, n=3: 0.16, n=4: 0.04, n≥5: `0.04 * (n / 4) ** -2` | n=1: 0.7, n≥2: `n**-0.75`, ×1.4 when `n * f0` in 2–4 kHz | `n**-0.55 * (1 + 1.5 * exp(-((n * f0 - 1500) / 900) ** 2))` | `n**-1.35` |
| `tau_ms` (B0..B3) | 20, 14, 10, 8 | 30, 20, 14, 12 | 50, 34, 20, 12 | 8, 6, 5, 5 | 14, 10, 8, 6 |
| `overshoot` (B0..B3) | 0, 0.3, 0.6, 0.8 | 0, 0.6, 0.3, 0.2 | 0, 0, 0.4, 1.0 | 0.2, 0.2, 0.1, 0 | 0, 0.3, 0.5, 0.6 |
| `overshoot_ms` | 25 | 30 | 40 | 15 | 20 |
| `release_ms` | 110 | 90 | 130 | 70 | 90 |
| `chiff_gain`, `chiff_harmonic`, `chiff_q`, `chiff_ms` | 0.12, 3, 6, 18 | 0.20, 2, 8, 25 | 0.06, 6, 5, 20 | 0.04, 8, 2, 8 | 0.10, 2, 6, 12 |
| `noise_gain`, `noise_harmonic`, `noise_q` | 0.010, 4, 1.5 | 0.018, 2, 2 | 0.014, 8, 1 | 0.006, 6, 1 | 0.008, 3, 1.5 |
| `pan_spread` | 0.6 | 0.6 | 0.7 | 0.5 | 0.8 |
| `detune_cents` | 1.0 | 1.2 | 1.5 | 0.8 | 1.5 |
| `drift_rate_hz` | (0.3, 0.8) | (0.25, 0.7) | (0.3, 0.9) | (0.2, 0.5) | (0.3, 0.9) |
| `drift_cents`, `drift_amp` | 0.4, 0.02 | 0.5, 0.03 | 0.6, 0.025 | 0.3, 0.015 | 0.5, 0.02 |

`band_energy(type)` = per-band `sum a_n**2` of `spectrum` at f0 = 261.63 Hz (no jitter, no taper), computed with `math` only. An unknown type falls back to `principal` (as today).

### Mixture composition and breaks (`sound/synth/mixture.py`)

- `LADDER = (1, 2, 3, 4, 6, 8, 12, 16, 24, 32)`: harmonic numbers of 8' (8', 4', 2 2/3', 2', 1 1/3', 1', 2/3', 1/2', 1/3', 1/4'). Tierce ranks are not modelled.
- `base_index(footage)`: the ladder index whose `h` is nearest to `8 / footage` in log2 (footage `None` -> 2', index 3).
- `default_choruses(footage)` = 4 if footage ≥ 2 (or None) else 3. User override 2..6 (`choruses` parameter; 0 = auto).
- `MIX_TOP_HZ = 5000.0`, `MIN_INDEX = 1` (a mixture never contains 8').
- `composition(note, footage, choruses) -> tuple[int, ...]`: `b = note - note % 6` (breaks only on C and F#); `f = 440 * 2 ** ((b - 69) / 12)` (nominal pitch, independent of tuning); `s = min(base_index, len(LADDER) - c)`; while `s > MIN_INDEX and f * LADDER[s + c - 1] > MIX_TOP_HZ: s -= 1`; return `LADDER[s : s + c]`. Example IV 2': note 36 -> (4, 6, 8, 12); note 72 -> (3, 4, 6, 8).
- `rank_gains(ranks) -> tuple[float, ...]`: `g_i = 10 ** (-0.75 * i / 20)` (higher ranks softer), normalised so that `sum g_i**2 == 1`.
- Each rank is one layer and one polyphony unit, with rank frequency `Tuning.key_frequency(note) * h` (pure above the tempered key) and its own per-pipe variation seeded with `rank = h`.

### Deterministic variation (`sound/synth/variation.py`)

`pipe_random(voice_id: int, rank: int, note: int) -> random.Random`, seeded with `(voice_id * 1_000_003 + rank * 1009 + note) ^ VARIATION_SALT` (`VARIATION_SALT = 0x5EED_0F_0A6A`). Python's `random.Random(int)` is deterministic across runs and platforms. Draw order is fixed: harmonic jitters 1..32, phases 1..32, then the static-vector jitters in table order. The same `(voice, rank, note)` always gives identical bytes; the engine's random start phase still varies per press (as today).

---

### Task 1: Live parameter table and wider voice state (Rust)

**Model:** implementer Sonnet 5.5 (medium); reviewer Sonnet 5.5 (medium). It changes the audio-thread contract (`BlockCtx`, `VoiceState`, a new command) shared by every source.

**Files:**
- Create: `native/organ_engine/src/params.rs`, `native/organ_engine/tests/params.rs`
- Modify: `src/source.rs`, `src/command.rs`, `src/engine.rs`, `src/table.rs` (ignores `params`), `src/lib.rs`, `src/py.rs`, `tests/no_alloc.rs`, `sound/native.py` (`REQUIRED_API_VERSION` + 1)
- Test: `tests/sound/test_native_engine.py`

**Interfaces:**
- Produces (Rust):

```rust
pub const PARAM_BLOCK_LEN: usize = 16;
pub const MAX_PARAM_BLOCKS: usize = 256;
pub const PARAM_GLIDE_MS: f32 = 20.0;
pub struct ParamTable { /* prev, cur, target: Box<[[f32; PARAM_BLOCK_LEN]]>; moving: fixed list of block ids */ }
impl ParamTable {
    pub fn new() -> ParamTable;                                          // all zeros
    pub fn set(&mut self, block: u16, values: &[f32; PARAM_BLOCK_LEN], glide: bool);
    // glide = false: prev = cur = target = values. glide = true: target = values, block marked moving.
    pub fn advance(&mut self, frames: usize, sample_rate: f32);
    // for moving blocks: prev = cur; cur += (target - cur) * (1 - exp(-frames / (PARAM_GLIDE_MS/1000 * sr)));
    // snap and unmark when every |target - cur| < 1e-6; non-moving blocks: prev = cur.
    pub fn get(&self, block: u16, index: usize) -> (f32, f32);           // (prev, cur); out of range -> (0, 0)
}
// source.rs
pub struct VoiceState { pub pos: f64, pub rate: f64, pub aux: [f32; 16], pub aux_i: [u32; 4], pub released: bool }
// Index C13: if plan 4 is merged, rebase on its struct (keep its `pos2: f64` and any other field it added) and only grow `aux` 8 -> 16;
// `VoiceState` stays `#[derive(Clone, Copy)]` plain data, and the size asserted/documented in plan 1's perf test is updated to the new value.
pub struct BlockCtx<'a> { pub sample_rate: f32, pub frames: usize, pub pitch: Option<&'a [f32]>, pub params: &'a ParamTable }
// command.rs
Command::SetParams { block: u16, values: [f32; PARAM_BLOCK_LEN], glide: bool }
// engine.rs
pub fn set_param_block(&self, block: u16, values: &[f32], glide: bool);  // values.len() <= PARAM_BLOCK_LEN, zero-padded; non-finite -> 0
```
  Block flow: drain commands (SetParams applies `ParamTable::set`), then `params.advance(frames, sr)` once per sub-block, before `bus.prepare`. Workers read `&ParamTable` only.
- Produces (Python `organ_engine`): `PARAM_BLOCK_LEN = 16`, `MAX_PARAM_BLOCKS = 256`, `Engine.set_param_block(block: int, values, glide: bool = True) -> None` (1-D float32 buffer of length ≤ 16; `ValueError` for a longer buffer or `block >= MAX_PARAM_BLOCKS`).

- [ ] **Step 1: Write the failing tests** (`tests/params.rs` unit tests on `ParamTable` and engine-level tests with a test `Source` that writes `params.get(0, 0)` as its output)

```rust
#[test] fn unglided_set_jumps()                       // set(0, v, false): get(0,0) == (v0, v0) on the next block
#[test] fn glided_set_reaches_target_in_about_five_time_constants()  // 1.0 -> 0.0 at 48 kHz, 512-frame blocks: cur < 0.01 after 100 ms, > 0.3 after 10 ms
#[test] fn glided_block_changes_have_no_steps()       // engine render of the test source: per-sample output step <= the block's (cur - prev) / frames + 1e-7
#[test] fn settled_blocks_stop_moving()               // after the snap, the moving list is empty (test accessor)
#[test] fn out_of_range_block_reads_zero()
#[test] fn table_source_ignores_params()              // plan 1 render tests unchanged
// tests/no_alloc.rs: render_does_not_allocate_with_param_changes: 200 set_param_block calls (glide) between renders
```
```python
# tests/sound/test_native_engine.py
def test_param_block_constants_and_validation(native)  # 17 values -> ValueError; block 256 -> ValueError
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `cargo test --manifest-path native/organ_engine/Cargo.toml --test params`
Expected: compile errors (`ParamTable` not found).

- [ ] **Step 3: Implement** the table, the `VoiceState`/`BlockCtx` changes (update every `BlockCtx` construction and `TableSource`), the command, the binding and both version bumps.

- [ ] **Step 4: Run every crate and engine test**

Run: `cargo test --release --manifest-path native/organ_engine/Cargo.toml; python tools/build_engine.py; python -m pytest tests/sound -q`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add native/organ_engine sound/native.py tests/sound/test_native_engine.py
git commit -m "feat(engine): glided live parameter blocks readable by every source"
```

---

### Task 2: `SynthSource` (Rust)

**Model:** implementer Sonnet 5.5 (high); reviewer Sonnet 5.5 (medium). Most of the sound quality and most of the CPU cost sit in this one render loop, and it must follow the algorithm above exactly, with no per-sample transcendental, allocation or aliasing.

**Files:**
- Create: `native/organ_engine/src/synth.rs`, `native/organ_engine/tests/synth.rs`
- Modify: `src/lib.rs`, `src/py.rs`, `tests/no_alloc.rs`, `tests/parallel.rs`, `sound/native.py` (`REQUIRED_API_VERSION` + 1)
- Test: `tests/sound/test_native_engine.py`

**Interfaces:**
- Consumes: Task 1 `ParamTable`, `VoiceState.aux[16]`; plan 2 `svf.rs` (`SvfCoefs`, `Svf::band`).
- Produces (Rust, `synth.rs`): constants `SYNTH_BANDS = 4`, `SYNTH_TABLE_LEN = 2048`, `STATIC_LEN = 23`, `LIVE_LEN = 12`, the `S_*` and `L_*` index constants of the design section, `CHUNK = 16`;

```rust
pub struct SynthSource { /* tables: Box<[f32]> (4 * 2048, band-major), statics: [f32; STATIC_LEN], block: u16, sample_rate: f32, svf coefs, seed: u32 */ }
impl SynthSource {
    pub fn new(tables: Box<[f32]>, statics: [f32; STATIC_LEN], block: u16, sample_rate: f32) -> Result<SynthSource, &'static str>;
    // errors: wrong table length, any non-finite value, block >= MAX_PARAM_BLOCKS
}
impl Source for SynthSource { /* release_mode() = Source; attack_ms() = 0; bytes() = tables + statics */ }
```
- Produces (Python `organ_engine`): `SYNTH_BANDS`, `SYNTH_TABLE_LEN`, `SYNTH_STATIC_LEN`, `SYNTH_LIVE_LEN`; `Engine.add_synth(tables, statics, block: int, sample_rate: int) -> int` (tables: C-contiguous float32, shape `(4, 2048)`; statics: float32, shape `(23,)`; copies with the GIL released, outside the control mutex; `ValueError` on bad shapes or values).

- [ ] **Step 1: Write the failing tests** in `tests/synth.rs`. Helper: a pipe at 220 Hz with band tables of single sines at harmonics 1, 3, 7, 15 (amplitude 0.5 each), `S_NOISE_GAIN = S_CHIFF_GAIN = S_OVER* = S_DRIFT_* = S_DETUNE = S_PAN = 0` unless stated; live block neutral (`L_VOLUME = L_BAND* = 1`, multipliers 1, `L_WIDTH = 1`), block 3, 48 kHz.

```rust
#[test] fn steady_state_is_the_sum_of_the_band_tables()        // after 1 s: output == sum of the four sines at the source phase within 1e-4; L == R
#[test] fn band_gains_scale_their_bands_only()                 // L_BAND3 = 0: DFT bin at 15*220 < -90 dB, other bins unchanged within 0.1 dB
#[test] fn attack_time_follows_tau_and_attack_multiplier()     // S_TAU0 = 0.02: e0 reaches 63 % at 20 ms ± 1 ms; with L_ATTACK = 2 at 40 ms ± 2 ms
#[test] fn overshoot_peaks_above_steady_and_settles()          // S_OVER3 = 1, S_OVER_TAU = 0.02: band-3 envelope peak > 1.3, within 2 % of 1 after 200 ms
#[test] fn chiff_is_a_decaying_band_limited_burst()            // S_CHIFF_GAIN 0.3, freq 660, Q 6, tau 0.02: output minus tonal has rms in [0, 20 ms] > 10x rms in [150, 200 ms]; spectrum of the burst peaks within 660 Hz ± 10 %
#[test] fn chiff_goes_inactive_and_costs_nothing()             // after 0.5 s the chiff flag is clear (aux flag test accessor)
#[test] fn noise_follows_its_multiplier()                      // S_NOISE_GAIN 0.01: rms(output - tonal) with L_NOISE 4 vs 1 == 4 ± 10 %; L_NOISE 0 -> output == tonal within 1e-6
#[test] fn release_ends_the_instance()                         // S_REL_TAU 0.05: render returns n < frames within 0.05 * ln(1e4) * 1.2 s of release; L_RELEASE 2 doubles it ± 10 %
#[test] fn detune_and_width_shift_the_pitch()                  // S_DETUNE 5 cents: measured f0 == 220 * 2^(5/1200) ± 0.05 cents; L_WIDTH 0 -> 220 exactly
#[test] fn pan_follows_width_live()                            // S_PAN 0.5: L_WIDTH 1 -> rms(R)/rms(L) == 1/0.5; set_param_block(width 0, glide) -> L == R after 120 ms, no step larger than the glide allows
#[test] fn pitch_buffer_modulates_the_step()                   // ctx.pitch = [2.0; n]: measured f0 doubles
#[test] fn drift_stays_within_its_depth()                      // S_DRIFT_PITCH 0.4, S_DRIFT_AMP 0.02, rate 0.5 Hz: over 4 s, f0 within ±0.45 cents, envelope within ±2.5 %
#[test] fn same_seed_same_output_and_random_changes_phase_only()
#[test] fn rejects_bad_construction()                          // table len 4*2047, NaN static, block 256
// tests/no_alloc.rs: render_does_not_allocate_with_synth_sources (300 synth instances, noise and chiff on, releases, param glides)
// tests/parallel.rs: parallel_synth_render_matches_single_thread (800 synth instances, threads 1 vs 4, max |a-b| < 1e-5)
#[test] #[ignore] fn perf_1000_synth_instances_512_frames()   // release build: prints p50/p99/max render_ns over 2000 blocks
```
```python
# tests/sound/test_native_engine.py
def test_synth_constants(native)   # SYNTH_BANDS 4, SYNTH_TABLE_LEN 2048, SYNTH_STATIC_LEN 23, SYNTH_LIVE_LEN 12
def test_add_synth_validates_shapes(native)
def test_add_synth_renders_stereo(native)  # neutral block, sine tables: non-silent, finite, active == 1
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `cargo test --manifest-path native/organ_engine/Cargo.toml --test synth`
Expected: compile errors (`SynthSource` not found).

- [ ] **Step 3: Implement** `synth.rs` exactly as in "Render algorithm", the binding and the version bump.

- [ ] **Step 4: Run every crate test, the perf line and the engine tests**

Run: `cargo test --release --manifest-path native/organ_engine/Cargo.toml; cargo test --release --manifest-path native/organ_engine/Cargo.toml -- --ignored --nocapture perf_1000; python tools/build_engine.py; python -m pytest tests/sound -q`
Expected: all pass; record the perf p99 in the commit message. If p99 is above 50 % of a 512-frame period, the reviewer rejects the task. The first remedies, in order: skip silent bands (`G_b * e_b < 1e-6`), process the two channels after the mono sum (already so), then a 4-wide manual unroll of the band loop.

- [ ] **Step 5: Commit**

```bash
git add native/organ_engine sound/native.py tests/sound/test_native_engine.py
git commit -m "feat(engine): multi-band synth pipe source with envelopes, noise, chiff and drift"
```

---

### Task 3: Python synth package: voicing, parameters, mixtures, variation, pipe builder

**Model:** implementer Sonnet 5.5 (medium); reviewer Sonnet 5.5 (medium). It turns the design tables into code; mismatches between the static layout and Rust, or a Nyquist slip, are silent until heard.

**Files:**
- Create: `sound/synth/__init__.py`, `sound/synth/layout.py`, `sound/synth/voicing.py`, `sound/synth/params.py`, `sound/synth/mixture.py`, `sound/synth/variation.py`, `sound/synth/pipe.py`
- Test: `tests/sound/test_synth_params.py`, `tests/sound/test_synth_mixture.py`, `tests/sound/test_synth_pipe.py`

**Interfaces:**
- Consumes: plan 2 `Tuning`; Task 2 constants (cross-checked by a `native` test).
- Produces (`params.py`, numpy-free):

```python
@dataclass(frozen=True)
class ParamSpec: minimum: float; maximum: float; default: float; label: str; advanced: bool = False; integer: bool = False
PARAM_SPECS: dict[str, ParamSpec] = {
    "aggression":  ParamSpec(0.0, 1.0, 0.5, "Aggression"),
    "brightness":  ParamSpec(0.0, 1.0, 0.5, "Brightness"),
    "width":       ParamSpec(0.0, 1.0, 0.5, "Width"),
    "volume_db":   ParamSpec(-24.0, 6.0, 0.0, "Volume"),
    "noise":       ParamSpec(0.0, 1.0, 0.5, "Noise", advanced=True),
    "attack":      ParamSpec(0.25, 4.0, 1.0, "Attack time", advanced=True),
    "release":     ParamSpec(0.25, 4.0, 1.0, "Release time", advanced=True),
    "progression": ParamSpec(-1.0, 1.0, 0.0, "Bass-treble progression", advanced=True),
    "choruses":    ParamSpec(0, 6, 0, "Mixture choruses (0 = auto)", advanced=True, integer=True),
}
BRIGHT_DB_PER_BAND = 5.0; SHARP_DB = 3.0; TREBLE_DB_PER_OCTAVE = 3.0
def clean_params(raw: object) -> dict[str, float]     # dict only; known keys; finite numbers (not bool); clamped; integers rounded; choruses 1 -> 2; values equal to the default dropped
def resolved(params: Mapping[str, float]) -> dict[str, float]   # every key, defaults filled
def live_block(voice_type: str, params: Mapping[str, float]) -> tuple[float, ...]   # LIVE_LEN values, mapping in the design table
def choruses_for(footage: Fraction | None, params: Mapping[str, float]) -> int      # params["choruses"] or mixture.default_choruses(footage)
```
- Produces (`voicing.py`): `TypeVoicing` (fields named as in the voicing table), `VOICINGS`, `spectrum(voice_type: str, n: int, f0: float) -> float`, `band_energy(voice_type: str) -> tuple[float, float, float, float]`, `voicing_for(voice_type: str) -> TypeVoicing` (unknown -> principal), `TARGET_RMS`, `HARMONIC_JITTER_DB`, `HEADROOM_CENTS`.
- Produces (`mixture.py`): `LADDER`, `MIX_TOP_HZ`, `MIN_INDEX`, `base_index`, `default_choruses`, `composition(note, footage, choruses)`, `rank_gains(ranks)`.
- Produces (`variation.py`): `VARIATION_SALT`, `pipe_random(voice_id, rank, note) -> random.Random`.
- Produces (`layout.py`): `STATIC_LEN = 23`, `LIVE_LEN = 12`, `S_*`/`L_*` index names, `BANDS = ((1,), (2, 3, 4), tuple(range(5, 11)), tuple(range(11, 33)))`, `TABLE_LEN = 2048`.
- Produces (`pipe.py`):

```python
@dataclass(frozen=True)
class SynthData:
    tables: np.ndarray    # float32 (4, 2048)
    statics: np.ndarray   # float32 (23,)
    block: int            # voice id
    sample_rate: int
def build_pipe_data(voice_id: int, voice_type: str, note: int, frequency: float, rank: int,
                    rank_gain: float, sample_rate: int) -> SynthData | None   # None = inaudible
class SynthPipe:          # what Voice.pipe(note) returns; plan 1 NativeMixer reads .audible and .layers()
    def __init__(self, voice_id, voice_type, footage, note, tuning, sample_rate, choruses) -> None
    audible: bool
    ranks: tuple[tuple[int, float, float], ...]       # (harmonic h or 0 for non-mixtures, frequency, rank gain)
    def layers(self) -> tuple[Layer, ...]            # Layer(("synth", voice_id, note, h), build, frequency / sample_rate, gain=1.0) per audible rank
```
  A non-mixture has one rank: `h = 0`, frequency `tuning.pipe_frequency(note, footage)`, gain 1. A mixture's ranks come from `composition(note, footage, choruses)`, with frequency `tuning.key_frequency(note) * h` and gain from `rank_gains`; the variation seed uses `rank = h`. `Layer.gain` stays 1.0 because the rank gain is baked into the tables (so `DEFAULT_GAIN` stays the only start gain).

- [ ] **Step 1: Write the failing tests**

```python
# tests/sound/test_synth_params.py
def test_clean_params():                     # {"aggression": 2, "brightness": "x", "foo": 1, "width": 0.5, "choruses": 3.6, "noise": True}
                                             # -> {"aggression": 1.0, "choruses": 4}
def test_neutral_live_block():               # live_block(t, {}) == (1.0, 1, 1, 1, 1, 0.0, 1, 1, 1, 1, 1, 1) for every type (abs 1e-9)
def test_brightness_tilts_upper_bands_monotonically()
def test_brightness_keeps_loudness():        # sum E_b * L_BAND_b**2 == sum E_b for brightness in 0, 0.25, 1 (rel 1e-6)
def test_aggression_shortens_attack_and_raises_chiff():   # aggression 1: L_ATTACK 0.5, L_CHIFF 4, L_OVERSHOOT 1.8; 0: 2, 0, 0.2
def test_noise_zero_is_silent_and_default_is_one()
def test_synth_modules_are_numpy_free():     # subprocess importing params, voicing, mixture, layout, variation: 'numpy' not in sys.modules
def test_layout_matches_the_native_module(native)   # STATIC_LEN, LIVE_LEN, TABLE_LEN, BANDS count
# tests/sound/test_synth_mixture.py
def test_iv_two_foot_composition_and_break():  # composition(36, Fraction(2), 4) == (4, 6, 8, 12); composition(72, Fraction(2), 4) == (3, 4, 6, 8)
def test_breaks_only_on_c_and_f_sharp():       # for every footage in (4, 2, 1 1/3, 1, 2/3) and c in 2..6: composition(n) != composition(n-1) only if n % 6 == 0
def test_never_contains_eight_foot()
def test_top_rank_respects_the_limit_until_the_floor():  # f(b) * top <= MIX_TOP_HZ unless s == MIN_INDEX
def test_rank_gains_are_power_normalised_and_falling()
def test_default_choruses()                    # 2' -> 4, None -> 4, 1' -> 3
# tests/sound/test_synth_pipe.py
@pytest.mark.parametrize("sr", [44100, 48000, 96000])
def test_no_harmonic_reaches_nyquist_with_modulation_headroom(sr):
    # every type, notes 0..127, footages 16, 8, 2, 1, mixtures: rfft of each band table; any bin n with weight > 0 satisfies
    # n * f0 * 2 ** (25 / 1200) <= 0.45 * sr, and no table has energy above bin 32
def test_tables_are_deterministic():           # two builds of (voice 7, principal, note 60): identical bytes; note 61 differs
def test_different_voices_differ():            # voice 7 vs 8, same note: tables differ
def test_steady_rms_matches_the_type_level():  # rms of the summed tables == TARGET_RMS * level * rank_gain (rel 1 %)
def test_statics_follow_the_layout():          # S_OCTAVE_POS == (note - 60) / 12; S_PAN sign alternates with note parity; |S_PAN| <= pan_spread; 
                                               # S_TAU0 for note 36 > for note 84 (pitch scaling)
def test_inaudible_pipe_has_no_layers():       # flute 1' note 127 at 44.1 kHz
def test_mixture_pipe_has_one_layer_per_rank():  # IV 2' note 36: 4 layers, rates == key_frequency * h / sr, source keys ("synth", v, 36, h)
def test_tuning_moves_every_rank()             # Tuning(415.0) -> ranks scaled by 415/440
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/sound/test_synth_params.py tests/sound/test_synth_mixture.py tests/sound/test_synth_pipe.py -v`
Expected: FAIL with `ModuleNotFoundError: sound.synth`.

- [ ] **Step 3: Implement** the package with the design-section values.

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `python -m pytest tests/sound -q`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add sound/synth tests/sound
git commit -m "feat(sound): synth voicings, parameters, mixture composition and pipe builder"
```

---

### Task 4: Engine integration: synth voices, live blocks, source removal, prewarm

**Model:** implementer Sonnet 5.5 (medium); reviewer Sonnet 5.5 (medium). Wiring with clear interfaces; the reviewer checks restart and removal order and the idle budget.

**Files:**
- Modify: `sound/sources.py` (re-export `SynthData`), `sound/native_mixer.py`, `sound/voice.py`, `sound/core.py`, `sound/protocol.py`, `sound/process.py`, `tests/sound/fakes.py` (`RecordingMixer.prepare/set_param_block`, `FakeNativeEngine.add_synth/set_param_block`; `RecordingMixer.remove_sources` already exists from plan 1 Task 6), `tests/test_sound_end_to_end.py`
- Test: `tests/sound/test_core.py`, `tests/sound/test_native_mixer.py`, `tests/sound/test_process.py`, `tests/sound/test_native_engine.py`

**Interfaces:**
- Consumes: Task 3 `SynthPipe`, `live_block`, `choruses_for`, `clean_params`; Task 1/2 engine methods; plan 2 `_install_mixer`, `Tuning`.
- Produces (`sound/protocol.py`): `VoiceAdded` and `VoiceChanged` gain `synth: tuple[tuple[str, float], ...] = ()` (sorted items of the cleaned parameter dict). Index C11: the field goes after plan 4's `sample` field (if plan 4 is merged), always has its default, and every construction of these messages (code and tests) uses keyword arguments only.
- Produces (`sound/native_mixer.py`): `register_uploader(SynthData, lambda e, d: e.add_synth(d.tables, d.statics, d.block, d.sample_rate))`; `NativeMixer.prepare(pipe) -> None` (upload every layer's source without starting); `NativeMixer.remove_sources(predicate) -> int` is reused from plan 1 Task 6 (index C2), not added again; synth layer source keys follow plan 1's convention `("synth", voice_id, note, ...)`; `NativeMixer.set_param_block(block: int, values: Sequence[float], glide: bool = True) -> None`.
- Produces (`sound/voice.py`): `Voice(voice_id, name, voice_type, footage, sample_rate, base_note=60, tuning=EQUAL_440, synth: Mapping[str, float] | None = None)`; `pipe(note)` returns a cached `SynthPipe`; `Voice.synth` (cleaned dict); `Voice.choruses` (from `choruses_for`); `Voice.set_synth(params) -> bool` returns `True` when the choruses changed (the pipes must be rebuilt).
- Produces (`sound/core.py`):
  - `_voice_added`: also `mixer.set_param_block(voice_id, live_block(type, synth), glide=False)`.
  - `_voice_changed`: when type, footage or effective choruses change: stop the voice's sounding keys, `mixer.remove_sources(lambda k: k[1] == voice_id)` (plan 1's predicate, so a type change also frees the voice's old table sources), rebuild, send the block with `glide=False`, `_sync()` (held keys restart). When only `synth` changed otherwise: `mixer.set_param_block(voice_id, live_block(...), glide=True)` and nothing else (no note off/on). Name only: nothing.
  - `_voice_removed`: `remove_sources` for that voice after its keys stop.
  - `_install_mixer` (plan 2): after modulation, resend every voice's block with `glide=False`.
  - Prewarm: `PREWARM_NOTES = range(36, 97)`; `SoundEngineCore.idle(budget_s: float) -> bool` builds and `prepare`s pending `(voice_id, note)` pipes until the queue is empty or `budget_s` has passed (checked after each pipe), and returns whether work remains. Drawn voices that sit on at least one keyboard are queued (in drawn order) on `DrawnState`, `VoiceAdded`, a rebuild and `_install_mixer`. A voice that stops being drawn is dropped from the queue; already built sources stay.
- Produces (`sound/process.py`), one merged control loop (index C12; plan 4's event queue and `flush_pending` included when plan 4 is merged): wait on the inbox with `poll(0.05)` (or `poll(0)` while the last `core.idle` returned `True`); handle any message; drain the loader event queue into `core.handle`; call `core.flush_pending()` if it exists; then, only while `inbox.poll(0)` is false, `core.idle(IDLE_BUDGET_S)` with `IDLE_BUDGET_S = 0.004` (at most 5 ms per pass). Messages always take priority. Never busy-spin: once `idle` returns `False`, the loop goes back to the 0.05 s wait.
- `tests/test_sound_end_to_end.py`: the rig keeps its assertions on fundamental peaks. Where an assertion compared harmonic content of the old single tables (`argmax` at the quint, quint peak > C4 peak), set the rig's voices to the `flute` type (fundamental-dominant) so the assertion keeps its meaning. If one still fails, replace it with "fundamental peak > 100 × median" and write the reason in the test.

- [ ] **Step 1: Write the failing tests**

```python
# tests/sound/test_core.py (RecordingMixer)
def test_voice_added_sends_its_live_block_without_glide()
def test_param_only_change_updates_the_block_without_restarting():
    # hold note 60; VoiceChanged(..., synth=(("brightness", 0.9),)) -> one set_param_block(v, live_block(...), True); no note_off/note_on recorded
def test_rebuild_removes_the_voice_sources():
    # hold note; VoiceChanged with choruses 5 on a mixture -> order: note_off, remove_sources(pred: true for ("synth", v, 60) and ("table", v, 60), false for keys of other voices), set_param_block(glide False), note_on
def test_voice_removed_frees_its_sources()
def test_new_mixer_resends_blocks_after_modulation()     # SettingsChanged new rate: set_modulation entries, then set_param_block(glide False), then note_on
def test_drawn_voices_are_prewarmed_in_idle_time():      # DrawnState({v}) -> idle(10.0) returns False; mixer.prepare called for 61 notes of v
def test_idle_never_exceeds_its_budget():                # fake clock: each build costs 1 ms; idle(0.004) prepares at most 5 pipes and returns True
def test_undrawn_voice_leaves_the_prewarm_queue()
# tests/sound/test_native_mixer.py (FakeNativeEngine)
def test_synth_data_is_uploaded_with_add_synth()
def test_prepare_uploads_without_starting()
def test_synth_keys_follow_the_plan_1_convention()      # key of a SynthPipe layer starts with ("synth", voice_id, note); plan 1's test_remove_sources_removes_only_matching_keys stays green
# tests/sound/test_process.py
def test_control_thread_runs_idle_when_the_inbox_is_empty()   # fake core: idle called, messages still handled first
def test_control_thread_waits_when_idle_has_no_work()     # idle returns False -> next wait uses timeout 0.05 (no busy loop); with plan 4 merged, loader events still drained
# tests/sound/test_native_engine.py (real engine)
def test_principal_sounds_at_the_tempered_pitch(native):  # note 69, width 0 (no detune): DFT peak at 440 Hz ± 0.5 Hz
def test_brightness_raises_upper_energy(native):          # energy above 2 kHz, brightness 1.0 vs 0.0: > +10 dB; total rms within 1.5 dB
def test_mixture_sounds_its_ranks(native):                # IV 2' note 48: peaks at 130.81 * (4, 6, 8, 12) Hz (± 1 %)
def test_live_change_on_a_held_note_does_not_retrigger(native):  # hold; set brightness 0.9; active count unchanged, no restart (handles unchanged)
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/sound -q`
Expected: the new tests FAIL.

- [ ] **Step 3: Implement**, then port `tests/test_sound_end_to_end.py` as described.

- [ ] **Step 4: Run the full suite**

Run: `python tools/build_engine.py; python -m pytest -q`
Expected: only the three known failures.

- [ ] **Step 5: Commit**

```bash
git add sound tests
git commit -m "feat(sound): synth voices in the engine core with live parameter blocks and prewarm"
```

---

### Task 5: Model, persistence and app-side sync

**Model:** implementer Sonnet 5.5 (medium); reviewer Sonnet 5.5 (medium). Additive model field plus one service method, following the existing voice-field pattern.

**Files:**
- Modify: `organizer/models/organ_objects.py`, `organizer/models/serialization.py` (if voice (de)serialization lives there), `organizer/services/organ_components/voices.py`, `organizer/services/organ_service.py`, `organizer/services/sound_service.py`
- Test: `tests/test_synth_params_model.py`, `tests/test_sound_service.py`

**Interfaces:**
- Consumes: Task 3 `clean_params` (numpy-free import from the app process).
- Produces:
  - `Voice.synth: dict[str, float] = field(default_factory=dict)`; written as `"synth": {...}` only when non-empty (additive, no version bump); read through `clean_params`.
  - `OrganService.set_voice_synth(voice_id: int, params: Mapping[str, float]) -> None`: stores `clean_params(params)`; no change -> no-op; otherwise `save_deferred()` (high-rate slider edits, like swell values). Like other voice edits, it reaches a profile file when the profile is saved.
  - `SoundService._voice_message` adds `synth=tuple(sorted(voice.synth.items()))`, so `sync_structure` sends `VoiceChanged` for parameter edits.
  - Voice copy paths (combination recall, profile load, import) copy `synth` unchanged; voice removal drops it.

- [ ] **Step 1: Write the failing tests**

```python
def test_synth_params_round_trip(tmp_path)                 # set_voice_synth(v, {"brightness": 0.8}); save; reload -> {"brightness": 0.8}
def test_defaults_are_not_written(tmp_path)                 # {"brightness": 0.5} -> no "synth" key in to_dict
def test_invalid_synth_params_are_cleaned_on_load(tmp_path) # {"aggression": 9, "x": 1} -> {"aggression": 1.0}
def test_profile_without_synth_loads_with_defaults(tmp_path)
def test_set_voice_synth_defers_the_save(tmp_path)          # organizer.json unchanged until flush()
def test_param_edit_sends_voice_changed(setup)              # sync_structure -> VoiceChanged(..., synth=(("brightness", 0.8),))
def test_app_process_stays_numpy_free()                     # subprocess: import organizer.ui.main_window; 'numpy' not in sys.modules
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/test_synth_params_model.py tests/test_sound_service.py -v`
Expected: the new tests FAIL.

- [ ] **Step 3: Implement.**

- [ ] **Step 4: Run the full suite**

Run: `python -m pytest -q`
Expected: only the three known failures (the golden profile test is unchanged because defaults are not written).

- [ ] **Step 5: Commit**

```bash
git add organizer tests
git commit -m "feat: per-voice synth parameters stored in the profile and sent to the engine"
```

---

### Task 6: Register context menu and Parameters dialog

**Model:** implementer Sonnet 5.5 (medium); reviewer Sonnet 5.5 (medium). A themed dialog with sliders, following `BaseDialog` and the existing context-menu wiring.

**Files:**
- Create: `organizer/ui/dialogs/synth_params_dialog.py`
- Modify: `organizer/ui/panels/voices_panel.py`, `organizer/ui/main_window.py`, `organizer/styles/*.qss` only if a new object name needs a rule (theme placeholders only)
- Test: `tests/test_synth_params_dialog.py`; `tests/test_dialogs.py` must keep passing (no `QMessageBox`)

**Interfaces:**
- Consumes: Task 3 `PARAM_SPECS`, `resolved`; Task 5 `set_voice_synth`; plan 2 `SoundService.engine_mode`.
- Produces:
  - Voice menu (index C10): use plan 4's hook `VoicesPanel._voice_menu_actions(voice) -> list[tuple[str, Callable[[], None]]]` and its `QMenu` (object name `voice-menu`, first item "Assign MIDI..."). Add "Parameters..." to the list when `sound_service.engine_mode == "synth"`. If plan 4 is not merged yet, create exactly that hook, menu name and item text here (right-click on the voice row's toggle, replacing its `_make_midi_assignable` call; other assignable widgets keep it), so plan 4 only adds "Sample voice...". There is no `_make_voice_context_menu` and no `voice-context-menu`.
  - `SynthParamsDialog(voice: Voice, organ_service, sound_service, parent)`: modeless `BaseDialog` titled `"Parameters: <voice label>"`; one dialog per voice (`MainWindow._synth_dialogs: dict[int, SynthParamsDialog]`; a second request raises the open one). Main controls: sliders for aggression, brightness and width (0–100 → 0–1) and volume (integer slider −48..12, one step = 0.5 dB, so −24..+6 dB = `volume_db` range) with value labels in dB. "Advanced" is a checkable button revealing noise (0–100), attack and release (log sliders −200..200 → `2 ** (v / 100)`), progression (−100..100 → −1..1) and, for mixtures only, a choruses combo ("Auto", 2–6). Buttons: "Reset to defaults" (clears the dict), "Revert" (restores the values the dialog opened with), "Close". Every value change calls `organ_service.set_voice_synth(voice_id, values)` then `sound_service.sync_structure()`, so the change is live while dragging. The dialog closes itself when the voice is removed or the profile is replaced (it listens to the window's render of `Panel.VOICES` and checks `voice_id in state.voices`).
  - Object names: `synth-aggression`, `synth-brightness`, `synth-width`, `synth-volume`, `synth-advanced`, `synth-noise`, `synth-attack`, `synth-release`, `synth-progression`, `synth-choruses`, `synth-reset`, `synth-revert`.

- [ ] **Step 1: Write the failing tests**

```python
def test_context_menu_offers_parameters_only_in_synth_mode(main_window)  # _voice_menu_actions texts: engine_mode "off" -> only "Assign MIDI..."; "synth" -> also "Parameters..."
def test_dialog_shows_stored_values(main_window)                         # brightness 0.8 -> slider 80
def test_slider_drag_sends_live_changes(main_window)                     # set slider values 60, 70 -> two set_voice_synth calls, sync_structure after each
def test_reset_to_defaults_clears_the_params(main_window)                # voice.synth == {}
def test_revert_restores_the_opening_values(main_window)
def test_choruses_only_for_mixtures(main_window)
def test_one_dialog_per_voice(main_window)
def test_dialog_closes_when_the_voice_is_removed(main_window)
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/test_synth_params_dialog.py -v`
Expected: FAIL (`ModuleNotFoundError`).

- [ ] **Step 3: Implement.**

- [ ] **Step 4: Run the full suite**

Run: `python -m pytest -q`
Expected: only the three known failures.

- [ ] **Step 5: Commit**

```bash
git add organizer tests
git commit -m "feat(ui): register context menu and live synth Parameters dialog"
```

---

### Task 7: Offline WAV renderer, perf test, documentation

**Model:** implementer Sonnet 5.5 (medium); reviewer Sonnet 5.5 (medium). A command-line tool over the real engine path; the reviewer checks that renders go through the same core, mixer and engine as live playing (otherwise plan 7b voices something else).

**Files:**
- Create: `tools/render_synth.py`, `tests/sound/test_render_synth.py`, `tests/sound/test_synth_perf.py`
- Modify: `CLAUDE.md`, `README.md`, `sound/README.md`, `.gitignore` (`renders/`)

**Interfaces:**
- Consumes: everything above; plan 2 `ModulationChanged`, `TuningChanged`.
- Produces: `tools/render_synth.py main(argv: list[str] | None = None) -> int`. It drives a real `SoundEngineCore` + `NativeMixer` + `organ_engine.Engine(threads=1, seed=1)` offline. It sends `FullSync` with one keyboard ("K", channel 1) and one voice, then `NoteEvent`s, and calls `engine.render` into `(frames, 2)` float32 blocks of 512 frames. Options:
  - `--type {principal,flute,string,reed,mixture}` (required), `--footage TEXT` (default `8`, mixtures `2`), `--name TEXT`
  - `--param NAME=VALUE` (repeatable; cleaned with `clean_params`), `--vary NAME=V1,V2,...` (one file per value)
  - `--notes 36,48,60,72,84` (default), `--sequence {single,chord,scale,repeat}` (single: each note alone, held `--hold` s then released; chord: all notes together; scale: chromatic run from the first to the last note, 0.25 s each; repeat: the first note pressed 6 times, 0.3 s on / 0.1 s off, to hear re-attacks during release)
  - `--hold 2.0`, `--tail 1.5` (seconds rendered after the release), `--rate 48000`, `--a4 440`, `--temperament equal`
  - `--swell 0..127` and `--tremolo` (send `ModulationChanged` for "K"; for plan 7b's swell/tremolo session)
  - `--legacy` (render with plan 1's single-table `VirtualPipe` instead of `SynthPipe`, for A/B)
  - `--out DIR` (default `renders/<timestamp>` under the scratch or current directory; `renders/` is git-ignored by this task), `--play` (play each file through `sounddevice` after rendering)
  - Output: 24-bit PCM stereo WAV via the `wave` module (TPDF dither is not needed at 24 bit), file names `<type>-<footage>-<sequence>-<note or range>[-<param>=<value>].wav`, and `index.txt` listing each file with all resolved parameters, the git commit hash and `voicing.py`'s SHA-256 (so plan 7b can tell renders apart). Peak-normalisation is off: levels are comparable between files. A render whose peak exceeds 0.99 prints a warning.
  - Exit codes: 0 success; 2 bad arguments; 3 native module missing (message names `python tools/build_engine.py`).

- [ ] **Step 1: Write the failing tests**

```python
# tests/sound/test_render_synth.py (skip without the native module)
def test_single_notes_render_24_bit_stereo(native, tmp_path):   # 2 notes, hold 0.2, tail 0.2 -> 2 files, sampwidth 3, 2 channels, 48000, frames == (0.4 s) ± 1 block
def test_vary_writes_one_file_per_value(native, tmp_path)       # --vary brightness=0.2,0.8 -> 2 files, index lists both values
def test_legacy_renders_the_old_tables(native, tmp_path)
def test_swell_and_tremolo_options_reach_the_engine(native, tmp_path)  # --swell 0 file rms < -20 dB of the open file
def test_missing_native_module_exits_3(monkeypatch, tmp_path)
def test_bad_param_exits_2(tmp_path)
# tests/sound/test_synth_perf.py (skipped unless ORGANIZER_PERF=1)
def test_1000_synth_instances_fit_half_a_512_buffer(native):
    # mixed types and notes, noise default, 1000 started layers, threads auto; 2020 blocks, drop 20: p99 < 0.5 * period, max < period
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/sound/test_render_synth.py -v`
Expected: FAIL (`ModuleNotFoundError: tools.render_synth`).

- [ ] **Step 3: Implement** the tool, add `renders/` to `.gitignore`, and update the docs. `CLAUDE.md` `sound/` section: the synth package (bands, static/live layout, `ParamTable`, `SynthSource`, prewarm, `remove_sources`), the render tool command line, and the rule that voicing constants live only in `sound/synth/voicing.py`, `sound/synth/params.py` (mapping constants) and `sound/expression.py`. `README.md`: the Parameters dialog. `sound/README.md`: the module list and the perf numbers measured in Step 4.

- [ ] **Step 4: Run the tests, the perf test and the full suite**

Run: `python -m pytest tests/sound/test_render_synth.py -v; $env:ORGANIZER_PERF=1; python -m pytest tests/sound/test_synth_perf.py -v -s; Remove-Item Env:ORGANIZER_PERF; python -m pytest -q`
Expected: PASS; perf p50/p99/max printed and written into `sound/README.md`; full suite only the three known failures.

- [ ] **Step 5: Commit**

```bash
git add tools/render_synth.py tests/sound .gitignore CLAUDE.md README.md sound/README.md
git commit -m "feat(tools): offline synth WAV renderer; synth perf test; docs"
```

---

## Execution models

See `2026-12-15-engine-process.md`. Controller and per-task: Sonnet 5.5 / Haiku 5.5 as above. Final whole-branch review: Opus 5.5, high effort, writes no code. Look specifically for: per-sample transcendental functions, allocation or `Arc` drops in `synth.rs` and `params.rs`; the Python/Rust layout constants agreeing; Nyquist safety at 44.1 kHz; live changes never restarting notes; sources freed on rebuild and removal; the app process staying numpy-free.

---

## Interfaces for later plans

- **Plan 7b (voicing):** change only `sound/synth/voicing.py` (type table, spectra), the mapping constants in `sound/synth/params.py` (`BRIGHT_DB_PER_BAND`, `SHARP_DB`, `TREBLE_DB_PER_OCTAVE`, the `L_*` formulas), `sound/synth/mixture.py` (`MIX_TOP_HZ`, rank taper) and `sound/expression.py` / plan 2's bus constants. Tests pin structure (ranges, monotonicity, Nyquist, determinism, loudness compensation), not voicing values, except the Rust DSP tests that set statics explicitly. `tools/render_synth.py` is the listening tool; its `index.txt` records the `voicing.py` hash.
- **Plan 4 (sampler):** `VoicesPanel._voice_menu_actions` carries both plans' items (C10); `NativeMixer.remove_sources(predicate)` (plan 1) frees one voice's mixer-owned sources, while sample sources stay with plan 4's bank (`SourceRef` is never removed by the mixer); `ParamTable` live blocks can carry per-voice volume and cent detune for sampler voices (a sample source reads block `voice_id` like `SynthSource` does), so its volume/tuning menu is live on held notes too.
- **Engine boundary:** `Engine.set_param_block`, `Engine.add_synth`, `PARAM_BLOCK_LEN`, `MAX_PARAM_BLOCKS`, `SYNTH_*` constants; `BlockCtx.params`; `VoiceState.aux` has 16 floats.
