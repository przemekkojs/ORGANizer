# Organ Engine Plan 6: Automatic Compass Extension Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Extend imported voices whose recorded pipes stop short, up to c4 (MIDI 96) on manuals and f1 (MIDI 65) on the pedal. Each missing pipe is made once, at import time or later from the library dialog, by transposing the pipe an octave lower up one octave. The transposition keeps the spectral envelope (formants), the attack and release durations, and rebuilds a seamless loop. The results are separate WAV files next to the originals, flagged as generated in the `.voice` file, and can be regenerated or deleted.

**Architecture:** A numpy-only DSP module (`voicelib/compass/dsp.py`) implements an octave pitch shift with a peak-locked phase vocoder (Laroche-Dolson region shifting with phase rotation) and static cepstral-envelope correction. `voicelib/compass/render.py` turns one source layer into a generated layer: it shifts the attack and release, matches the level to the trend of the top real pipes, rebuilds and bakes the loop, and writes 24-bit WAVs with content-hashed names. `voicelib/compass/extend.py` plans which keys to make (numpy-free), writes them, and updates the `.voice` atomically through `Library.save_voice`; it also removes generated layers. All of it runs in plan 5's import worker process: as the `compass_hook` after an import, and as a new `CompassJob` request from the library dialog. The app process still never imports numpy.

**Tech Stack:** Python 3.11+, numpy (already a dependency; no scipy), plan 3 `voicelib`, plan 5 worker and dialogs, pytest.

**Spec:** `docs/superpowers/specs/2026-12-15-organ-engine-design.md` (Polish), section 7 (extension to c4/f1 from pipes an octave lower, formant correction, no shortening of attack and release, done once at import into separate files, off per voice, intentionally partial voices default off, fully automatic), section 4 (generated files sit next to the originals and can be deleted or regenerated). Builds on plan 3 (`VoiceFile`, `LayerData`, `Library.save_voice`, `read_wav_info`, `read_frames`, `measure_pitch`, `partial_compass`), plan 4 (`SampleSpec` is the bank key: paths plus ranges) and plan 5 (`compass_hook`, `RunImport.extend_compass`, `voicelib.features.COMPASS_EXTENSION`, `LibraryDialog._extra_import_actions`, progress phase `"extend"`). Plans 3, 4 and 5 must be merged first.

## Global Constraints

- **Qt tests without pytest-qt:** a `qtbot` parameter below is shorthand for the repo's pattern (`tests.fakes.qt_app()`, `tests.fakes.wait_until`); do not add pytest-qt (see plan 5's Global Constraints).
- numpy only (no scipy, no new dependency). Every module that imports numpy is imported only in the worker process; `voicelib/compass/targets.py` and `voicelib/compass/__init__.py` stay numpy-free, because the app imports them for the preview checkbox.
- Originals are never modified. Generated audio lives in `<import>/audio/generated/<voice_id>/`; deleting it plus the generated layers returns the voice to exactly its imported state (spec 4).
- Generated file names contain a content hash (`<note>-<hash8>.wav`, `<note>-<hash8>-rel.wav`), where the hash covers the source file identities and ranges, `ALGORITHM_VERSION` and the parameters. A regeneration that would change the audio therefore changes the path, and plan 4's bank (keyed by path and range) reloads it. Plan 3's layout line `audio/generated/<voice_id>/<note>.wav` is superseded (index conflict list).
- The `.voice` format version stays 1: generated layers use existing fields (`generated=True`), and the extension record lives in `VoiceFile.extra["compass_extension"]`, which plan 3 preserves on read and write.
- Pitch fields of a generated layer: `sounding_note` and `nominal_hz` of the source shifted by the octaves; `pitch_hz` = source `pitch_hz * 2**octaves` (or `None` when the source has none); `pitch_source` and `tuning_deviation_cents` copied from the source. An octave keeps the pitch class, so the temperament stays right. A voice whose import tuning is `"unknown"` stays "unknown" (plan 4's `playback_rate` rule applies; index conflict list).
- Deterministic: the same input and parameters give byte-identical files (no random numbers, no time stamps in WAVs).
- Tests use generated signals only (spec 11). Known failures on the base commit: `tests/test_engine_benchmark.py::test_no_loss_at_1000_msgs_per_second_mixed`, `tests/test_engine_benchmark.py::test_keyboard_path_p99_under_2ms`, `tests/test_theme_integration.py::test_full_window_builds_with_stylesheet_applied`. Gate: no failures except these three.

## Review Focus

1. **Formant correction must not destroy the tone.** A gain curve taken from a noisy envelope can cut the upper harmonics by 30 dB or amplify noise above the last harmonic. Pinned by Task 2 `test_ground_truth_pipe_is_matched_within_2_db` and `test_gain_curve_is_clamped_and_flat_below_the_fundamental`.
2. **The loop clicks or drifts.** A phase vocoder output is not exactly periodic. The rebuilt loop must have a whole number of new periods and a baked crossfade, and stay inside the written range. Pinned by Task 3 `test_rebuilt_loop_is_seamless` and `test_loop_never_exceeds_the_written_range`.
3. **Stereo image collapses or phases.** Channels shifted independently drift apart in phase. Pinned by Task 2 `test_stereo_phase_relation_is_kept`.
4. **Regeneration reuses a stale path** (plan 4 would keep the old audio), or removal deletes original files. Pinned by Task 4 `test_changed_parameters_give_new_paths`, `test_same_parameters_give_the_same_bytes_and_paths` and `test_remove_restores_the_imported_voice_exactly`.
5. **Mixtures and very high ranks.** Doubling a 1' rank at c3 gives pitches no organ has. Pinned by Task 1 `test_layers_above_the_pipe_limit_break_back` (reused unshifted from the octave below, like a mixture break).

---

## Decisions this plan makes

- **Which notes:** only upward. Target top = 65 when the voice's keyboard compass spans at most 32 notes (pedal), else 96. Missing keys = `max(real keys) + 1 .. target top`. Source key for target `n` = `n - 12`, or `n - 24` when `n - 12` is not a real key (at most two octaves; anything further is skipped with a note). Only real (non-generated) keys are sources.
- **Per layer:** each source layer gives one generated layer. Layers with `sounding_note = None` (unpitched, noise) are reused unchanged (same file references, `generated=True`, no new file). Layers whose shifted pitch would exceed `MAX_PIPE_HZ = 8372.0` (MIDI 120) are reused unshifted from the source key ("break back", as mixtures do). Others are transposed.
- **Default per voice:** `not partial_compass` (plan 3/5). A voice with nothing missing shows no checkbox.
- **DSP choice:** a peak-locked phase vocoder with identical analysis and synthesis hops keeps every duration exactly (attack, sustain, release), so no separate time-stretch is needed. For an octave shift, rotating each peak region by its own instantaneous frequency gives coherent partials at exactly twice the frequency. A static (per layer) cepstral envelope from the sustain is more stable than a per-frame one; the gain curve is `G(f) = (E(f) / E(f/2)) ** ENVELOPE_STRENGTH`, clamped. `ENVELOPE_STRENGTH` defaults to 1.0; the listening task (Task 6) can tune it.
- **Level:** sustain RMS of the generated pipe = source sustain RMS shifted by the top-octave level trend (linear fit of sustain dB over the top 12 real keys of the same rank, clamped to -1.0..+0.5 dB per semitone, times the semitone distance).
- **Output files:** 24-bit PCM, the source's sample rate and channel count, TPDF-free (plain rounding; the noise floor of 24 bit is far below the recordings), peak-limited to -0.1 dBFS by a gain (never clipped; a note is added if the gain drops below the level target by more than 1 dB).
- **Extension record** in `VoiceFile.extra["compass_extension"]`: `{"algorithm": ALGORITHM_VERSION, "params": {...}, "target_top": 96, "keys": [90, ...], "skipped": [...]}`.

---

## File Structure

| File | Change |
|---|---|
| `voicelib/compass/__init__.py` | Create (numpy-free re-exports of `targets`) |
| `voicelib/compass/targets.py` | Create: target range, missing keys, extension plan (numpy-free) |
| `voicelib/compass/dsp.py` | Create: STFT, cepstral envelope, octave shift |
| `voicelib/compass/render.py` | Create: layer rendering, level, loop rebuild, WAV writing, hashing |
| `voicelib/compass/extend.py` | Create: `extend_voice`, `remove_extension`, `regenerate`, worker hook |
| `voicelib/wav.py` | Modify: `write_wav24(path, frames, sample_rate, loops, unity_note)` (production writer) |
| `voicelib/features.py` | `COMPASS_EXTENSION = True` |
| `voicelib/worker_protocol.py`, `voicelib/worker_session.py`, `voicelib/worker.py` | `CompassJob`, `CompassDone`, `Recompute.extend`, hook wiring |
| `organizer/ui/dialogs/import_preview_dialog.py`, `organizer/services/import_rules.py` | extension column enabled, estimate |
| `organizer/ui/dialogs/library_dialog.py`, `organizer/ui/dialogs/compass_dialog.py`, `organizer/ui/panels/import_flow.py` | Modify/Create: library actions |
| `tests/voicelib/synth_pipes.py` | Create: synthetic rank generator for quality tests |
| `tools/compass_listen.py` | Create: A/B renders for listening |
| `CLAUDE.md`, `README.md`, `voicelib/README.md` | Modify |

---

### Task 1: Targets and extension plan (numpy-free)

**Model:** implementer Sonnet 5.5; reviewer Opus 5.5. Small rules, but they decide what is generated for every voice.

**Files:**
- Create: `voicelib/compass/__init__.py`, `voicelib/compass/targets.py`
- Modify: `tests/voicelib/test_imports.py` (both modules numpy-free)
- Test: `tests/voicelib/test_compass_targets.py`

**Interfaces:**
- Consumes: plan 3 `VoiceFile`, `KeyLayers`, `LayerData`.
- Produces:

```python
MANUAL_TOP = 96
PEDAL_TOP = 65
PEDAL_MAX_SPAN = 32
MAX_OCTAVES = 2
MAX_PIPE_HZ = 8372.0
def target_top(compass: tuple[int, int]) -> int            # PEDAL_TOP if span <= 32 and compass[1] <= PEDAL_TOP + 2, else MANUAL_TOP (a short treble-only "dessus" stop such as 60..91 is a manual stop, not a pedal one)
def missing_top_keys(keys: Iterable[int], compass: tuple[int, int]) -> tuple[int, ...]
@dataclass(frozen=True)
class LayerPlan: layer_index: int; mode: str; octaves: int     # mode "transpose" | "reuse" | "break"
@dataclass(frozen=True)
class KeyPlan: target: int; source: int; octaves: int; layers: tuple[LayerPlan, ...]
@dataclass(frozen=True)
class ExtensionPlan: keys: tuple[KeyPlan, ...]; skipped: tuple[int, ...]
def plan_extension(voice: VoiceFile) -> ExtensionPlan
```
Rules: real keys are those with at least one layer where `generated` is false. `"reuse"` for `sounding_note is None`; `"break"` when `pitch_hz` (or `nominal_hz` if `pitch_hz` is `None`) times `2**octaves` exceeds `MAX_PIPE_HZ` (the layer is reused unshifted, `octaves` 0 in the LayerPlan); else `"transpose"`. `skipped` = targets with no real source within `MAX_OCTAVES`.

- [ ] **Step 1: Write the failing tests**

```python
def test_target_top_manual_and_pedal()                 # (36, 96) -> 96; (36, 65) -> 65; (36, 62) -> 65; (60, 91) -> 96; (53, 84) -> 96
def test_missing_keys_only_above_the_top()             # keys 36..89 on (36, 96) -> 90..96; gaps inside are not filled
def test_source_is_one_octave_down_then_two()          # keys 36..77 -> targets 78..89 from 66..77, 90..96 from 66..72 (2 octaves)
def test_targets_beyond_two_octaves_are_skipped()
def test_unpitched_layers_are_reused()
def test_layers_above_the_pipe_limit_break_back()      # pitch_hz 5000 at the source: 10000 > 8372 -> "break", octaves 0
def test_generated_keys_are_not_sources()              # an extended voice extended again plans nothing new
def test_modules_are_numpy_free()
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/voicelib/test_compass_targets.py -v`
Expected: FAIL (`ModuleNotFoundError: voicelib.compass`).

- [ ] **Step 3: Implement.**

- [ ] **Step 4: Run** `python -m pytest tests/voicelib -q`. Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add voicelib/compass tests/voicelib
git commit -m "feat(voicelib): compass extension targets and plan"
```

---

### Task 2: DSP: octave shift with envelope correction

**Model:** implementer Fable 5.2; reviewer Opus 5.5. The hardest numerical code in the plan; subtle phase errors only show up as quality metrics.

**Files:**
- Create: `voicelib/compass/dsp.py`, `tests/voicelib/synth_pipes.py`
- Test: `tests/voicelib/test_compass_dsp.py`

**Interfaces:**
- Produces (`dsp.py`):

```python
ALGORITHM_VERSION = 1
@dataclass(frozen=True)
class ShiftParams:
    envelope_strength: float = 1.0
    gain_floor_db: float = -24.0
    gain_ceiling_db: float = 6.0
    peak_floor_db: float = -70.0         # peaks below max - 70 dB are not shifted (their bins are dropped)
    def key(self) -> str                 # stable text for hashing, e.g. "s1.0;f-24.0;c6.0;p-70.0"
def frame_size(sample_rate: int) -> int  # next power of two >= 0.085 * sample_rate (4096 at 44.1/48 kHz)
def stft(x: np.ndarray, n: int, hop: int) -> np.ndarray            # x: (frames,), Hann, zero-padded by n at both ends; -> (m, n//2+1) complex
def istft(spec: np.ndarray, n: int, hop: int, length: int) -> np.ndarray   # Hann synthesis, divided by the summed squared window; crops the padding
def cepstral_envelope(mag: np.ndarray, sample_rate: int, f0: float) -> np.ndarray
def gain_curve(envelope: np.ndarray, sample_rate: int, f0: float, octaves: int, params: ShiftParams) -> np.ndarray
def octave_shift(x: np.ndarray, sample_rate: int, f0: float, octaves: int,
                 params: ShiftParams = ShiftParams(), sustain: tuple[int, int] | None = None) -> np.ndarray
    # x: (frames, channels) float64; returns the same shape
```

Algorithm (exact):
1. `n = frame_size(sr)`, `hop = n // 4`. Mid signal `m = mean over channels`. `S_ch = stft(x[:, c])` for each channel, `S_mid = stft(m)`.
2. **Envelope** (once per call): average magnitude `A = mean |S_mid|` over the frames covering `sustain` (default: the middle half of the signal). `cepstral_envelope(A)`: `c = irfft(log(max(A, 1e-9)))`; keep quefrencies `0..q` and their mirror, with `q = max(8, floor(0.5 * sr / f0))` (half the period, so harmonics are smoothed out); `E = exp(rfft(c_liftered).real)`.
3. **Gain curve** for `octaves = k`, ratio `r = 2**k`: for output bin `j` with frequency `f`, `G[j] = (E(f) / E(f / r)) ** strength`, with `E` interpolated linearly in bins; in dB clamped to `[gain_floor_db, gain_ceiling_db]`; below `r * f0 * 0.75` (under the new fundamental) `G` is held at its value there. Applying the curve per output bin turns the shifted partial `h` (source amplitude at `h * f0`) into `E(r * h * f0)`, the source envelope at its new frequency.
4. **Peaks** per frame on `|S_mid|`: local maxima over +/-2 bins and above `max(|S_mid| of the frame) * 10**(peak_floor_db/20)`. Regions of influence: bins between the midpoints to the neighbouring peaks.
5. **Instantaneous frequency** of peak `p` at bin `b`: `omega = 2*pi*b/n + princarg(phi_t[b] - phi_{t-1}[b] - 2*pi*b*hop/n) / hop` (radians per sample), from `S_mid`. The first frame uses `2*pi*b/n`.
6. **Shift:** target bin `b' = round(r * omega * n / (2*pi))`, shift `d = b' - b`. Rotation `theta_p(t) = theta_q(t-1) + (r - 1) * omega * hop`, where `q` is the previous frame's peak whose target bin is nearest to `b'` (within 2 bins), else `theta_p = (r - 1) * angle(S_mid[t, b])` (a new peak starts coherent with doubled phase). For each channel and each bin `i` of the region: `Y_ch[t, i + d] += G[i + d] * S_ch[t, i] * exp(1j * theta_p)`, skipping targets outside `0..n/2`. Using the same `d` and `theta` for all channels keeps the inter-channel phase relation.
7. `y_ch = istft(Y_ch)`, same length as the input. No other gain (level is Task 3's).

`tests/voicelib/synth_pipes.py` (test helper, numpy): `formant_envelope(f) -> dB` (two resonances, 1.2 kHz and 3.5 kHz, plus -6 dB/oct tilt), `pipe(note, sr=48000, seconds=3.0, attack_ms=60, release_ms=300, stereo=False, a4=440.0) -> (frames, loop)`: harmonics `h * f0` up to 12 kHz with amplitudes from `formant_envelope` in absolute frequency, a raised-cosine attack, a sustain, an exponential release, fixed per-harmonic phases from a seeded generator, stereo as a delayed copy (0.3 ms) with -2 dB. A rank built this way is the ground truth: `pipe(84)` is what extending `pipe(72)` should produce.

- [ ] **Step 1: Write the failing tests** (each measures on generated signals)

```python
def test_frame_size()                                  # 48000 -> 4096, 44100 -> 4096, 96000 -> 8192
def test_stft_istft_round_trip()                       # max error < 1e-9 on noise
def test_envelope_follows_formants()                   # from pipe(60): E within 3 dB of formant_envelope at 0.5..8 kHz
def test_gain_curve_is_clamped_and_flat_below_the_fundamental()
def test_pitch_is_exactly_one_octave_up():             # pipe(69) shifted: measure_pitch == 880 Hz +/- 1 cent; octaves=2 -> 1760 +/- 1 cent
def test_ground_truth_pipe_is_matched_within_2_db():
    # shift pipe(72) -> compare harmonic amplitudes (sustain, harmonics below 8 kHz) with pipe(84): mean abs dB error < 2,
    # and a naive 2x resampling of pipe(72) has an error > 4 dB (the test proves the correction matters)
def test_attack_and_release_durations_are_kept():      # 10-90 % attack rise and the -20 dB release time within 5 ms of the source's
def test_no_spurious_energy_between_harmonics():       # sustain energy outside +/-3 bins of the harmonics < -40 dB of total
def test_stereo_phase_relation_is_kept():              # stereo pipe: inter-channel phase of the fundamental over the sustain, std < 0.1 rad
def test_deterministic()                               # two runs -> identical arrays
def test_noise_like_input_does_not_blow_up()           # white noise in, peak out <= 4x peak in, finite
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/voicelib/test_compass_dsp.py -v`
Expected: FAIL (`ModuleNotFoundError`).

- [ ] **Step 3: Implement** `dsp.py` as specified. Vectorise per frame (peaks with numpy comparisons, regions with `np.searchsorted`); the loop over frames is Python. Budget: a 10-second stereo 48 kHz sample in under 2 s on the user's machine; measure and write the time in the task report.

- [ ] **Step 4: Run** `python -m pytest tests/voicelib/test_compass_dsp.py -v`. Expected: PASS. If the 2 dB ground-truth metric fails, do not loosen it: report the measured error per harmonic to the controller.

- [ ] **Step 5: Commit**

```bash
git add voicelib/compass/dsp.py tests/voicelib
git commit -m "feat(voicelib): peak-locked octave shift with cepstral envelope correction"
```

---

### Task 3: Layer rendering: level, loop rebuild, files

**Model:** implementer Opus 5.5; reviewer Opus 5.5. Loop placement and file ranges must agree exactly with plan 4's reader.

**Files:**
- Create: `voicelib/compass/render.py`
- Modify: `voicelib/wav.py` (`write_wav24`)
- Test: `tests/voicelib/test_compass_render.py`

**Interfaces:**
- Consumes: Task 2 `octave_shift`, `ShiftParams`, `ALGORITHM_VERSION`; plan 3 `read_wav_info`, `read_frames`, `LayerData`, `AttackData`, `ReleaseData`, `Library.audio_path`.
- Produces:

```python
LOOP_XFADE_MS = 50.0
LEVEL_SLOPE_RANGE = (-1.0, 0.5)        # dB per semitone
def write_wav24(path: Path, frames: np.ndarray, sample_rate: int, *, loops: tuple[tuple[int, int], ...] = (), unity_note: int | None = None) -> None   # in voicelib/wav.py; loop end written inclusive
def level_slope(rank_levels: dict[int, float]) -> float     # key -> sustain dB of the top 12 real keys; least squares, clamped; 0.0 with < 3 points
def sustain_db(frames: np.ndarray, loop: tuple[int, int] | None) -> float
def rebuild_loop(y: np.ndarray, loop: tuple[int, int], new_period: float, sample_rate: int) -> tuple[np.ndarray, tuple[int, int]]
def content_hash(layer: LayerData, octaves: int, params: ShiftParams, level_db: float) -> str   # sha256 of a canonical JSON, first 8 hex
@dataclass(frozen=True)
class RenderedLayer: layer: LayerData; files: tuple[str, ...]; notes: tuple[str, ...]
def render_layer(library: Library, import_folder: str, voice_id: str, source: LayerData, target_note: int,
                 octaves: int, level_db: float, params: ShiftParams) -> RenderedLayer
```
Rules:
- `render_layer` reads the attack range `attack.start .. (loop[1] if loop else end)` and the release range with `read_frames`, converts to float64, shifts each with `octave_shift(f0 = source.pitch_hz or source.nominal_hz, sustain = loop or middle half)`, scales so that the attack's `sustain_db` equals the source's plus `level_db`, and limits the common gain so no sample exceeds -0.1 dBFS (a note when the limit costs more than 1 dB). The release uses the same gain.
- `rebuild_loop`: `p = new_period`; keep the loop start `s`; length `L = round(round(L0 / p) * p)` with `L0` the old length; refine the end `e = s + L` within `+/- p/2` by the maximum normalised cross-correlation between `y[s : s + 2p]` and `y[e : e + 2p]` (bounded by the array), then bake an equal-power crossfade of `X = min(LOOP_XFADE_MS ms, L // 4, s)` frames: `y[e - X + i] = cos^2 * y[e - X + i] + sin^2 * y[s - X + i]`. Returns the array cut at `e` and `(s, e)` (exclusive end). Without a source loop nothing is rebuilt.
- File names: `audio/generated/<voice_id>/<target_note>-<hash>.wav` and `...-rel.wav`, relative to the import folder; the new `LayerData` copies the source with the new `attack` (`start 0`, `end = len`, `loop = (s, e)`, `loop_crossfade_ms = None` since it is baked), `release` (`start 0`, `end = len`, other fields copied), `sounding_note`/`nominal_hz`/`pitch_hz` per the Global Constraints, `bits = 24`, `float_samples = False`, `generated = True`. A release that is the attack file itself (Polyphony style) is rendered from its own range into its own `-rel` file.
- `"reuse"` and `"break"` layers are not rendered: the source `LayerData` is copied with `generated = True` and no new files.

- [ ] **Step 1: Write the failing tests**

```python
def test_write_wav24_reads_back_with_plan3_reader(tmp_path)    # frames, loops, unity note round-trip through read_wav_info/read_frames
def test_level_slope_fit_and_clamp()
def test_rebuilt_loop_is_seamless():
    # shifted synthetic pipe: loop length within 0.5 % of a whole number of new periods; the RMS of the first difference
    # across the junction (y[e-1] -> y[s]) is under 2x the median first-difference RMS of the sustain
def test_loop_never_exceeds_the_written_range()
def test_render_layer_writes_files_and_layer(tmp_path)          # mini library voice: files exist, LayerData fields as specified
def test_level_matches_target(tmp_path)                         # sustain_db(generated) == sustain_db(source) + level_db +/- 0.2
def test_peak_limit_adds_a_note(tmp_path)
def test_shared_attack_release_file(tmp_path)                   # Polyphony-style source -> separate -rel file
def test_hash_changes_with_params_and_algorithm()
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/voicelib/test_compass_render.py -v`
Expected: FAIL.

- [ ] **Step 3: Implement.**

- [ ] **Step 4: Run** `python -m pytest tests/voicelib -q`. Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add voicelib tests/voicelib
git commit -m "feat(voicelib): render generated pipes with level trend and rebuilt loops"
```

---

### Task 4: Extend, regenerate and remove a voice

**Model:** implementer Opus 5.5; reviewer Fable 5.2. It rewrites `.voice` files that profiles depend on; a half-written state must never be saved.

**Files:**
- Create: `voicelib/compass/extend.py`
- Test: `tests/voicelib/test_compass_extend.py`

**Interfaces:**
- Consumes: Tasks 1-3; plan 3 `Library`, `CancelToken`, `ProgressFn`, `Progress`.
- Produces:

```python
@dataclass(frozen=True)
class ExtensionResult: rel_path: str; keys: tuple[int, ...]; skipped: tuple[int, ...]; notes: tuple[str, ...]
def extend_voice(library: Library, rel_path: str, *, params: ShiftParams = ShiftParams(),
                 progress: ProgressFn | None = None, cancel: CancelToken | None = None) -> ExtensionResult
def remove_extension(library: Library, rel_path: str) -> bool        # True when something was removed
def regenerate(library: Library, rel_path: str, **kw) -> ExtensionResult   # remove_extension + extend_voice
def worker_hook(library, report, extend_stop_ids, progress, cancel) -> ReportSummary   # plan 5 CompassHook
```
Rules:
- `extend_voice` calls `remove_extension` first (so it is also "regenerate"), plans with `plan_extension`, computes the level trend per rank from the top 12 real keys (`sustain_db` on the source attack ranges), renders into a fresh `audio/generated/.tmp-<uuid>/` folder, then moves the files into `audio/generated/<voice_id>/` (created) and saves the voice with the new `KeyLayers` appended in note order and `extra["compass_extension"]` set, through `Library.save_voice` (atomic). On cancel or error the tmp folder is removed and the voice file is untouched. Progress phase `"extend"`, one step per target key, `current` = voice name and note.
- Files left in `audio/generated/<voice_id>/` that the new `.voice` does not reference are deleted after the save (an old hash). Plan 4 holds files by path, so a running engine keeps its open copy until its next job.
- `remove_extension`: drops all `KeyLayers` whose layers are all `generated`, drops generated layers from mixed keys, deletes `extra["compass_extension"]`, saves, then deletes `audio/generated/<voice_id>/`. A voice without generated layers is left untouched (returns False).
- `worker_hook`: for each `ImportedVoice` whose `stop_id` is in `extend_stop_ids`, `extend_voice`; one note per voice with skipped keys or limiter notes; returns the summary with `extension_notes`. A failure in one voice becomes a note; the import itself stays done.

- [ ] **Step 1: Write the failing tests** (a library built with plan 3's builders and `synth_pipes`: a voice with keys 36..89 on (36, 96), stereo)

```python
def test_extend_adds_keys_90_to_96(tmp_path)                    # .voice has 90..96, generated layers, files exist, extra record
def test_extended_voice_plays_through_plan4_plan_voice(tmp_path) # plan 4 plan_voice builds specs for the new keys (no numpy-free requirement here)
def test_same_parameters_give_the_same_bytes_and_paths(tmp_path)
def test_changed_parameters_give_new_paths(tmp_path)            # envelope_strength 0.5 -> new names; old files deleted
def test_remove_restores_the_imported_voice_exactly(tmp_path)   # .voice JSON equal to the pre-extension text; folder gone
def test_cancel_leaves_the_voice_untouched(tmp_path)            # cancel at the 2nd key: same .voice text, no tmp folder
def test_partial_voice_is_extended_only_when_asked(tmp_path)    # worker_hook skips stop ids not in the set
def test_hook_turns_a_failure_into_a_note(tmp_path, monkeypatch)
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/voicelib/test_compass_extend.py -v`
Expected: FAIL.

- [ ] **Step 3: Implement.**

- [ ] **Step 4: Run** `python -m pytest tests/voicelib -q`. Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add voicelib/compass/extend.py tests/voicelib
git commit -m "feat(voicelib): extend, regenerate and remove generated compass pipes"
```

---

### Task 5: Worker and UI integration

**Model:** implementer Sonnet 5.5; reviewer Opus 5.5. Wiring through interfaces plan 5 prepared.

**Files:**
- Modify: `voicelib/features.py` (`COMPASS_EXTENSION = True`), `voicelib/worker_protocol.py`, `voicelib/worker_session.py`, `voicelib/worker.py`, `organizer/services/import_session.py`, `organizer/services/import_rules.py`, `organizer/ui/dialogs/import_preview_dialog.py`, `organizer/ui/dialogs/library_dialog.py`, `organizer/ui/panels/import_flow.py`
- Create: `organizer/ui/dialogs/compass_dialog.py`
- Test: `tests/voicelib/test_worker_session.py`, `tests/test_import_preview_dialog.py`, `tests/test_library_dialog.py`, `tests/test_compass_dialog.py`

**Interfaces:**
- Consumes: Task 4; plan 5 `WorkerSession(compass_hook=...)`, `Recompute`, `LibraryDialog._extra_import_actions`, `ImportSession`; plan 4 `SoundService.reload_samples()`.
- Produces:
  - `Recompute.extend: frozenset[int] = frozenset()` (new last field). `TotalsReady` gains `extension_ram_16: int = 0`, `extension_ram_24: int = 0`: for each selected stop id in `extend`, the RAM of the source ranges of its planned transposed layers (estimate from the preview's `WavInfo`, same rule as plan 3's RAM estimate). `totals_text` adds `f" (+{x/2**30:.2f} GB for extended compasses)"` when non-zero.
  - `CompassJob(request_id: int, library_root: str, items: tuple[tuple[str, bool], ...])` (rel_path, True = extend/regenerate, False = remove) and the reply `CompassDone(request_id: int, notes: tuple[str, ...], changed: tuple[str, ...])` (voice ids). `ImportSession.compass_job(library_root, items) -> int` and the signal `compass_done = Signal(object)`.
  - `voicelib.worker.run` passes `compass_hook=voicelib.compass.extend.worker_hook` (imported inside `run`, which already runs in the child).
  - Preview: the "Extend compass" column is enabled; rows with no missing keys show an empty, disabled cell; the tooltip says `f"Adds keys {first}-{last} from the octave below."` (from `missing_top_keys(row.keys, compass)`; `VoiceRow` gains `compass: tuple[int, int]` from the voice's keyboard).
  - Library dialog: `_extra_import_actions(info)` returns "Extend compass..." (opens `CompassDialog`: the import's voices with checkboxes, checked = currently extended, disabled when nothing is missing; OK sends a `CompassJob` with the differences, shows `ImportProgressDialog`, then the notes) and "Remove generated pipes" (a `confirm`, then a `CompassJob` removing every extended voice of the import). After `CompassDone`, when the active profile uses any changed voice id (`voices[*].sample.voice_id`), `sound_service.reload_samples()`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/voicelib/test_worker_session.py
def test_import_with_extension_adds_keys(mini_set_short, tmp_path)   # mini set variant with keys 36..89
def test_compass_job_extends_and_removes(tmp_path)
def test_recompute_reports_extension_ram(mini_set_short, tmp_path)
# tests/test_import_preview_dialog.py
def test_extend_column_enabled_with_missing_keys_tooltip(qtbot)
# tests/test_compass_dialog.py
def test_dialog_sends_only_the_differences(qtbot)
# tests/test_library_dialog.py
def test_remove_generated_asks_and_sends_a_job(qtbot, monkeypatch)
def test_changed_voice_in_active_profile_reloads_samples(main_window, monkeypatch)
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/voicelib/test_worker_session.py tests/test_import_preview_dialog.py tests/test_compass_dialog.py tests/test_library_dialog.py -q`
Expected: the new tests FAIL.

- [ ] **Step 3: Implement.**

- [ ] **Step 4: Run the full suite, including slow tests**

Run: `python -m pytest -q -m "slow or not slow"`
Expected: only the three known failures. The slow numpy-free test from plan 5 must still pass (the app never imported `voicelib.compass.dsp`).

- [ ] **Step 5: Commit**

```bash
git add voicelib organizer tests
git commit -m "feat: compass extension in the import worker, preview and library dialog"
```

---

### Task 6: Listening tool, docs and an optional listening session with the user

**Model:** tool and docs: implementer Sonnet 5.5, reviewer Haiku 5.5. The listening session: the controller (Opus 5.5) with the user.

**Files:**
- Create: `tools/compass_listen.py`
- Modify: `CLAUDE.md`, `README.md`, `voicelib/README.md`

**Interfaces:**
- Produces: `python -m tools.compass_listen <library voice .voice path> --out <folder> [--strength 0.0,0.5,1.0] [--seconds 4]`. It picks up to three real keys `k` in the top real octave whose `k - 12` is real, renders `k` from `k - 12` with each strength (leave-one-octave-out), and writes `k-real.wav` and `k-gen-s<strength>.wav` (attack + 3 s of loop + release, 24-bit) plus `pairs.txt` with a shuffled A/B key for blind comparison, and the measured harmonic-envelope error in dB per file. It runs in its own process (numpy is fine in a tool).

- [ ] **Step 1:** Write the tool and a smoke test `tests/voicelib/test_compass_listen.py::test_tool_writes_pairs` on a synthetic library voice. Run it and confirm it fails, implement, then run `python -m pytest tests/voicelib/test_compass_listen.py -q` (PASS).
- [ ] **Step 2:** Docs. `CLAUDE.md`: `voicelib/compass` (targets numpy-free, dsp/render/extend worker-only), the generated layout with hashed names, `extra["compass_extension"]`, `CompassJob`. `README.md`: what compass extension does, how to turn it off per voice, regenerate and remove. `voicelib/README.md`: the algorithm in short and the parameters.
- [ ] **Step 3:** Run `python -m pytest -q` (only the three known failures) and commit:

```bash
git add tools/compass_listen.py tests/voicelib CLAUDE.md README.md voicelib/README.md
git commit -m "feat(tools): compass extension listening pairs; docs"
```

- [ ] **Step 4 (optional, controller with the user):** Ask the user to pick two voices from a real import (a principal and a reed). Run the tool on both, then have the user listen blind to the pairs (`pairs.txt` stays closed until they answer) and say for each pair which is real and how close the generated one sounds (1-5), at strengths 0.0, 0.5 and 1.0. Record the answers. If one strength is clearly preferred, change the `ShiftParams` default in a follow-up commit (the hash changes, so existing extensions are regenerated only when the user asks). Then ask them to play an extended voice in the app across the old top key and say whether the join is audible.

---

## Execution models

- **Controller session:** Opus 5.5. It runs the listening session in Task 6 Step 4 with the user.
- **Per task:** see each task's **Model:** line. Task 2 uses a Fable 5.2 implementer because it is the most demanding numerical work in the plan. Task 4 gets a Fable review because it rewrites voice files that profiles use.
- **Final whole-branch review:** Opus 5.5. Look for: numpy reachable from the app process; any write outside `audio/generated/`; a regenerated file reusing a path with different content; generated layers that change `pitch_source` semantics; loops that end past the written data.
- **Fallback when Fable 5.2 is unavailable:** Opus 5.5 implements Task 2 (then a second, independent Opus 5.5 review with a fresh context in place of the single review) and reviews Task 4.

---

## Interfaces for later plans

- **Plan 8 (distribution):** nothing new; the DSP runs in the import worker process.
- **Plan 9 (archives):** extension runs after the archive import like after a folder import (same `compass_hook`); it reads only the library copy, never the extraction folder.
- **Library:** `voicelib.compass.extend.extend_voice / remove_extension / regenerate`, `ALGORITHM_VERSION`, `ShiftParams`, `VoiceFile.extra["compass_extension"]`.
