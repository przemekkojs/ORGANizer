# Organ Engine Plan 4: Sampler Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** In the profile mode "Sampler", ORGANizer plays voices from the plan 3 voice library. Each voice plays attack, then loop, then one release with a phase-aligned crossfade. A background loader in the engine process loads the samples with progress and cancel, checks them against a system-wide RAM limit and locks them in RAM. The profile names each voice's library voice, volume and cents. Voices that cannot sound are marked in Registers.

**Architecture:** Rust gets a `SampleSource` (the plan 1 `Source` trait). It reads its file ranges itself (GIL released), keeps them as 16-bit or packed 24-bit in `VirtualAlloc` memory and locks that memory with `VirtualLock`. It plays with 4-point cubic interpolation, loops seamlessly (with an optional loop crossfade baked in at load time) and crossfades into the release from a start point chosen by a precomputed phase-alignment table. On the Python side, the engine process gets a `SampleLoader` thread with a small worker pool. The loader owns the sample bank: it frees sources that are no longer needed first, then estimates RAM, refuses or loads, and aborts and frees the new sources if the limit is crossed. It then hands a finished `LoadedVoice` set to the core through an event queue. The core keeps sample sources independent of the mixer, so a change of tuning, sample rate or device only recomputes playback rates and never reloads anything. The app stores a `SampleVoiceRef` per voice in the profile (profile version 4), sends it with the voice messages, shows progress and cancel in a modeless dialog, and marks silent voices in Registers.

**Tech Stack:** Rust (crate `native/organ_engine`, PyO3, `windows-sys` memory APIs), Python 3.11+, numpy (engine process only), psutil (engine process), `voicelib` (plan 3), PySide6, pytest.

**Spec:** `docs/superpowers/specs/2026-12-15-organ-engine-design.md` (Polish): section 6 (Sampler), the sampler parts of sections 3, 4, 8, 10 and 11, and section 13 (RAM figures). It builds on the "Interfaces for later plans" sections of `2026-12-15-engine-1-rust-core.md`, `2026-12-15-engine-2-expression.md` and `2026-12-15-engine-3-library-import.md`. Plans 1, 2 and 3 must be merged first.

## Global Constraints

- Python 3.11+, Windows 10 target. `midi/` and `sound/` stay Qt-free. `sound/` never imports `organizer` or `midi`, but it may import `voicelib`. The app process never imports numpy, numba or `organ_engine` (`tests/test_sound_entry.py`), and `voicelib` keeps numpy lazy (spec 11).
- No allocation, deallocation, blocking lock, file access or syscall in the Rust render path, including `Source::release`, other than what plan 1 already does there by design (waking the parked worker pool and reading `Instant` for the timing stats); sample sources add none (spec 6: "wątek audio nigdy nie czyta dysku"; spec 11). `tests/no_alloc.rs` covers sample sources.
- Attack, then loop, then release on key up, with a smooth transition: no audible click and no dip. One release, the one for the longest hold (spec 6; plan 3 picks it). A re-press during a release layers a new sound (plan 1 instances).
- Pitch comes from the samples; the footage in the profile is only a label. Keys outside the voice's compass are silent (spec 6).
- Playback rate and gain follow the plan 3 `.voice` rules ("Interfaces for later plans", `.voice` schema v1): `rate = (A_t / A_s) * 2 ** ((T_t[pc] - T_s[pc]) / 1200) * 2 ** (cents / 1200) * sr_file / sr_out`, with `pc = sounding_note % 12`. For "original", `T_t = T_s` (only A shifts). An unpitched layer uses `A_t / A_s` only. Gain = `layer.gain_db + voice volume_db` (plus this plan's fixed `SAMPLER_GAIN_DB`).
- Sample memory: 16 bit by default, 24 bit optional, as a global setting (`SoundSettings.sample_bits`) (spec 6).
- RAM limit: `UiSettings.memory_limit_percent`, a percentage of total physical memory, counting every program. Before loading: an estimate, and a refusal if it does not fit. During loading: checks, and on crossing the limit an abort that frees what this attempt loaded. No partial loading. The limit is checked only while loading; nothing is freed automatically later (spec 6).
- Sample memory is locked in RAM when Windows allows it. A failure is a warning, not an error (spec 6).
- Loading runs in the background with a progress bar and a stop button (spec 6).
- Mode change releases every sound and the previous mode's memory. A profile switch frees the old samples before loading new ones. A change of device, driver, buffer or sample rate never reloads samples (spec 3).
- The profile refers to a voice by library voice id plus relative path. A missing voice or file makes the voice silent and marked, and the profile still loads (spec 4). Profile export contains no audio.
- Tests use no foreign recordings: every WAV, `.voice` and library is generated by code (plan 3 `tests/voicelib/builders.py`). Tests against real sets are optional and skip when the folder is absent (spec 11).
- All dialogs go through `BaseDialog`, with no hard-coded colours (spec 10, CLAUDE.md). Theme roles that exist: `warning`, `info`, `error`, `text_secondary`, `disabled_text`.
- Known failures on the base commit (from plan 1): `tests/test_engine_benchmark.py::test_no_loss_at_1000_msgs_per_second_mixed`, `tests/test_engine_benchmark.py::test_keyboard_path_p99_under_2ms`, `tests/test_theme_integration.py::test_full_window_builds_with_stylesheet_applied`. Every task's gate is "no failures except these three". This plan adds no tab.

## Review Focus

1. **Releasing a full chord in a tutti (hundreds of pipes in one block).** No click, no dip and no dropout. Release work is O(1) per instance (a table lookup, no search). Pinned by Task 2 `release_crossfade_has_no_dip_at_any_loop_position`, `release_crossfade_has_no_click` and `perf_2000_sample_instances_with_mass_release`.
2. **Switching profile or mode, or picking voices quickly, while a load runs.** Never two jobs at once. Old samples are freed before the estimate. Shared samples are not reloaded. Nothing leaks. Pinned by Task 6 `test_new_job_supersedes_running_job_without_freeing_shared` and `test_frees_unneeded_before_estimating`, and Task 7 `test_mode_switch_to_synth_frees_the_bank`.
3. **Another program takes RAM during the load, so the limit is crossed half-way.** The load aborts, frees what this attempt loaded, the affected voices are marked "not loaded", and the app keeps working. Pinned by Task 6 `test_limit_crossed_during_load_aborts_and_frees`.
4. **A moved or replaced library, a deleted audio file, or a `.voice` from a newer format.** The profile loads. The voice is silent (or partial) and marked with the reason. Pinned by Task 6 `test_missing_and_broken_library_voices_are_reported` and Task 10 `test_silent_voice_is_marked_in_registers`.
5. **The audio device is unplugged (stream closed) while samples are being freed.** The memory is still returned to Windows, and the estimate is not inflated by sources that are already dead. Pinned by Task 7 `test_idle_pump_frees_loader_sources_while_the_stream_is_closed` (on top of plan 1's idle pump tests).

---

## Decisions this plan makes (the spec and plans 1-3 leave them open)

- **24-bit storage is packed (3 bytes per sample).** `i32` would need 17 GB for Caen front (spec 13), above a 75 % limit on a 32 GB machine together with other programs. Decoding is one unaligned 4-byte little-endian load, `<< 8`, then an arithmetic `>> 8`. Each buffer ends with 8 pad bytes, so the load never reads past the allocation. The plan 3 RAM formula (`x 3`) already assumes this.
- **Interpolation is 4-point cubic Hermite (Catmull-Rom).** Linear interpolation audibly dulls the top octave at ratios near 1, and the perf test (Task 2) has to show that cubic still meets the plan 1 budget. If it does not, the implementer switches the `const INTERPOLATION: Interp` to `Linear` and reports this to the controller. Rates above 1 (for example 48 kHz files at 44.1 kHz output) are not anti-aliased; the folding stays above 20 kHz for the sets in spec 13.
- **Release transition: phase-aligned linear crossfade.** A linear crossfade of two equal-frequency signals at phase difference φ dips to `|cos(φ/2)|`, so without alignment a dip is certain for some release positions. So alignment is part of this plan, not an optional follow-up. It follows the GrandOrgue-style table: at load time, for the first `min(2 periods, release_len / 2, 4096)` frames of the release (mono mix), store the first offset for each of 32 normalised amplitude buckets times 2 slope signs. At key up, read the sustain's current normalised value and slope (two interpolated frames), look up the offset, and start the release head there. That is O(1) on the audio thread. Without a pitch (unpitched layer) or a release shorter than 2 periods, the offset is 0.
- **Inferred Hauptwerk fields** (plan 3 marks them *(inferred)*):
  - `AttackData.loop_crossfade_ms` is honoured as a crossfade baked into the loop at load time. It is clamped to `[0, 100]` ms, to the frames before the loop start and to half the loop. Justification: on a seamless loop, baking in the crossfade is inaudible (the two crossfaded regions are nearly identical), and it removes the click on a loop that is not seamless. A misread field therefore cannot hurt.
  - `ReleaseData.crossfade_ms` is honoured as the release crossfade length, clamped to `[10, 200]` ms, with a default of 30 ms when absent. Justification: any value inside the clamp sounds acceptable with alignment.
  - `auto_scale` and `phase_align` are stored by plan 3 and ignored here. We always align (which supersedes `phase_align`), and with a single release (multiple releases are a spec non-goal), scaling the release to the attack's current level would need a per-layer envelope table for an unverified meaning.
- **Attack fade-in:** 1 ms (`SAMPLE_ATTACK_MS`) through the plan 1 engine envelope, so a start frame that is not at a zero crossing does not click. A layer without a release sample uses the plan 1 `Ramp { ms: NO_RELEASE_FADE_MS = 100.0 }`. An attack without a loop plays to its end and then stops, even while the key is held.
- **Sampler level:** `SAMPLER_GAIN_DB = -12.0` on top of the `.voice` gains (tuned by ear in Task 12).
- **Where the RAM check runs:** in the engine process, with `psutil.virtual_memory()` (`used = total - available`), behind an injectable `MemoryProbe`. The process that allocates is the one that measures, psutil is already a dependency, and no Rust code is needed for it. Refuse when `used + estimate > limit% x total`. Abort when `used > limit% x total` at any check during the load (after each finished file, at most every 50 ms).
- **Memory and locking:** every sample buffer is its own `VirtualAlloc(MEM_COMMIT|MEM_RESERVE, PAGE_READWRITE)` and is released with `VirtualFree` (memory goes back to Windows at once, which is what the estimate needs). Locking first grows the process working-set minimum with `SetProcessWorkingSetSizeEx(min, max, QUOTA_LIMITS_HARDWS_MIN_DISABLE | QUOTA_LIMITS_HARDWS_MAX_DISABLE)` in 256 MiB steps (min = locked bytes + 128 MiB reserve, max = min + 1 GiB), then calls `VirtualLock` on the buffer. After the first failure (for example `ERROR_WORKING_SET_QUOTA` 1453 or `ERROR_PRIVILEGE_NOT_HELD` 1314), locking is disabled for the rest of the process, so thousands of failing calls are avoided. Every later buffer is unlocked, and one warning carries the code. When freeing takes locked bytes more than 512 MiB below the working-set minimum, the minimum shrinks back. On non-Windows targets this is a plain heap buffer with `NotRequested`.
- **Loader threads:** one coordinator thread (`SampleLoader`) plus `LOAD_THREADS = 4` workers (`ThreadPoolExecutor`), with at most 8 files in flight. Rust reads and converts each file range inside `Engine.add_sample` with the GIL released, so the workers really run in parallel. Python reads only WAV headers (`voicelib.read_wav_info`). The handoff to the audio thread is plan 1's: `add_sample` builds the `Arc<dyn Source>` outside the control mutex and pushes `AddSource` over the command ring. Freeing uses `remove_source`, and the memory comes back on the control side in `flush()`.
- **Jobs are always the full desired set.** Every change (FullSync, a picked voice, a removed voice, new bits or library root) submits `LoadJob(voices = every sampler voice's ref)`. The loader diffs the job against its bank. A newer job supersedes a running one between files, without freeing what is already loaded (the next diff frees what is not needed). A user cancel or a limit abort frees everything that attempt loaded. Results are installed only when a job finishes (all or nothing per job): voices whose samples were already loaded keep playing, and the rest stay silent with a reason.
- **Profile switch:** sources not needed by the new profile are freed first ("stare próbki są najpierw zwalniane"); sources the new profile also uses stay loaded.
- **Sample sources are independent of the mixer.** `NativeMixer` gets a `SourceRef(source_id)` source type that it does not own and never removes. Plan 2's `_install_mixer` (tuning, sample rate, FullSync) therefore keeps the samples, and `SamplerVoice.set_tuning` / `set_sample_rate` only recompute rates.
- **Commands while the stream is closed:** plan 1 drains the command ring only inside `render`. While the stream is closed, `remove_source` therefore never takes effect and freed memory never comes back. Plan 1 Task 7 (index C4) now provides the idle pump on the engine process main thread (256-frame scratch buffer, output discarded, then `flush`, every 50 ms while no stream is open); this plan relies on it and adds no copy.
- **Unknown source tuning** (`SourceTuning.source == "unknown"`): the voice plays at `sr_file / sr_out x 2 ** (cents/1200)`, with no A or temperament correction, because `A_s = 440` is only a placeholder there.
- **Silent and partial voices:** a layer whose files are missing or unreadable is skipped. A voice with some layers left plays and is marked "partial"; a voice with none is silent. In Sampler mode a voice without a `SampleVoiceRef` is silent ("no-sample"). The footage, type and synth model are never used as a fallback.
- **Profile reference:** `Voice.sample: SampleVoiceRef | None` is saved as an optional `"sample"` key on the voice (additive) and is written only when set. The profile version goes to 4 (`SUPPORTED_VERSIONS = (1, 2, 3, 4)`), so older builds refuse such profiles instead of silently dropping the reference. A malformed `"sample"` value loads as `None` (the profile still loads). `OrganService.set_voice_sample` behaves like `update_voice`: the change reaches the engine at once and is saved with the profile (not auto-saved, unlike plan 2's engine options, because it is part of the instrument).
- **Ranges:** volume `-40.0 .. +12.0` dB, cents `-100.0 .. +100.0`.
- **Library resolution** (plan 3): `voice_id` first, through an index built from `Library.voices()` once per job; then `rel_path`. A found voice whose path differs from the stored one is used without rewriting the profile.

---

## File Structure

Rust (`native/organ_engine/`):

| File | Change |
|---|---|
| `src/sample_mem.rs` | Create: `SampleMemory` (VirtualAlloc buffer, lock accounting), `LockOutcome`, `locked_bytes`, `force_lock_failure` |
| `src/sample_load.rs` | Create: `PcmFormat`, `SampleError`, `read_interleaved` (file range -> interleaved f32) |
| `src/sample.rs` | Create: `Storage`, `SampleParts`, `SampleSource` (cubic, loop, aligned release crossfade), `build_sample` |
| `src/source.rs` | Modify: `VoiceState.pos2: f64` |
| `src/lib.rs`, `src/py.rs` | Modify: modules, `API_VERSION` + 1, `Engine.add_sample`, `locked_bytes`, `_force_lock_failure`, `SAMPLE_STORAGE_BITS` |
| `Cargo.toml` | Modify: `windows-sys` features for `Win32_System_Memory`, `Win32_System_Threading` (check names against the crate docs) |
| `tests/sample.rs` | Create |
| `tests/no_alloc.rs`, `tests/parallel.rs` | Modify: sample sources; ignored perf test |

Python engine side (`sound/`):

| File | Change |
|---|---|
| `sound/protocol.py` | Modify: `VoiceSample`, `VoiceAdded.sample`, `VoiceChanged.sample`, `SamplerConfig`, `LoadCancel`, `LoadProgress`, `LoadFinished`, `SamplerStatus` |
| `sound/sample_pitch.py` | Create: `SAMPLER_GAIN_DB`, `playback_rate`, `layer_gain` (numpy-free) |
| `sound/samples.py` | Create: `SampleSpec`, `LayerPlan`, `VoicePlan`, `plan_voice`, `SourceRef` |
| `sound/sampler_voice.py` | Create: `LoadedLayer`, `LoadedVoice`, `SampledPipe`, `SamplerVoice`, `SilentVoice` |
| `sound/sample_loader.py` | Create: `MemoryProbe`, `PsutilProbe`, `LoadJob`, `SamplesLoaded`, `SampleLoader` |
| `sound/native_mixer.py` | Modify: `SourceRef` uploader, not owned |
| `sound/core.py` | Modify: sampler mode, `SamplerConfig`/`LoadCancel`/`SamplesLoaded`, `flush_pending`, `mixer_gain` |
| `sound/process.py` | Modify: loader, report queue, event queue, idle pump, shutdown order |
| `sound/native.py` | Modify: `REQUIRED_API_VERSION` + 1 |
| `tests/sound/fakes.py` | Modify: `FakeNativeEngine.add_sample`, `FakeProbe`, `RecordingLoader` |

App (`organizer/`):

| File | Change |
|---|---|
| `organizer/models/sample_ref.py` | Create: `SampleVoiceRef`, ranges, `read_sample_ref` |
| `organizer/models/organ_objects.py` | Modify: `Voice.sample`, to/from dict |
| `organizer/models/engine_options.py` | Modify: `SELECTABLE_ENGINE_MODES` gains `"sampler"` |
| `organizer/services/organ_components/voices.py`, `organizer/services/organ_service.py` | Modify: `set_voice_sample` |
| `organizer/services/profile_store.py`, `organizer/services/engine_mode_migration.py` | Modify: version 4 |
| `organizer/services/sound_service.py` | Modify: sample refs in voice messages, `SamplerConfig`, load signals, silence, cancel |
| `organizer/ui/dialogs/sample_load_dialog.py`, `organizer/ui/dialogs/sample_voice_dialog.py` | Create |
| `organizer/ui/panels/engine_panel.py`, `organizer/ui/panels/voices_panel.py`, `organizer/ui/main_window.py`, `organizer/styles/main.qss` | Modify |
| `tools/sampler_import.py` | Create: import selected stops of an installed set into the library (manual testing) |
| `tests/golden/profile_tree.json` | Regenerate (version 4) |
| `CLAUDE.md`, `README.md`, `sound/README.md` | Modify |

---

### Task 1: Rust sample memory, locking and file reading

**Model:** implementer Opus 5.5; reviewer Opus 5.5. `unsafe` Windows FFI and accounting shared across threads; the reviewer checks every exit path for a leaked or double-freed buffer.

**Files:**
- Create: `native/organ_engine/src/sample_mem.rs`, `native/organ_engine/src/sample_load.rs` (unit tests inside, `#[cfg(test)]`)
- Modify: `native/organ_engine/src/lib.rs` (modules), `native/organ_engine/Cargo.toml` (`windows-sys` features)

**Interfaces:**
- Produces (`sample_mem.rs`):

```rust
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum LockOutcome { Locked, NotLocked(u32 /*GetLastError code*/), NotRequested }
pub struct SampleMemory { /* ptr: NonNull<u8>, len: usize, locked: bool */ }
impl SampleMemory {
    pub fn alloc(len: usize) -> Result<SampleMemory, SampleError>;  // zeroed; VirtualAlloc on Windows, Vec<u8> elsewhere
    pub fn as_slice(&self) -> &[u8];
    pub fn as_mut_slice(&mut self) -> &mut [u8];
    pub fn len(&self) -> usize;
    pub fn lock(&mut self) -> LockOutcome;          // grows the working set, then VirtualLock; once disabled -> NotLocked(first code)
}
impl Drop for SampleMemory { /* VirtualFree (implicitly unlocks); subtract from locked bytes; shrink rule */ }
unsafe impl Send for SampleMemory {} unsafe impl Sync for SampleMemory {}   // immutable after build; comment names the invariant
pub fn locked_bytes() -> u64;
pub fn force_lock_failure(code: Option<u32>);       // test hook: every lock() returns NotLocked(code) without calling Windows
pub const WS_RESERVE: usize = 128 << 20; pub const WS_STEP: usize = 256 << 20;
```
- Produces (`sample_load.rs`):

```rust
#[derive(Debug, Clone, Copy)]
pub struct PcmFormat { pub data_offset: u64, pub channels: u16, pub bits: u16, pub float: bool, pub block_align: u16, pub frames: u64 }
#[derive(Debug)] pub enum SampleError { Io(String), Format(String), Alloc(usize) }
/// Frames [start, end) of the file's data chunk, as interleaved f32 in [-1, 1],
/// with min(channels, 2) channels (mono stays mono). end is clamped to fmt.frames.
pub fn read_interleaved(path: &Path, fmt: &PcmFormat, start: u64, end: u64) -> Result<Vec<f32>, SampleError>;
```

Decisions:
- Lock accounting is a global `Mutex<LockState { locked: u64, ws_min: u64, disabled: Option<u32>, forced: Option<u32> }>`. It is never touched by the audio thread: `SampleMemory` is dropped on the control side (plan 1 garbage ring and `flush`).
- Supported formats: PCM 16, 24 or 32 bit and IEEE float 32, as `voicelib.wav` accepts them. Any other combination is `SampleError::Format`. Channels beyond the first two are dropped. Reads use `File::open` (read-only), `seek` to `data_offset + start * block_align` and one `read_exact` of the range.

- [ ] **Step 1: Write the failing unit tests**

```rust
// sample_load.rs (tests write their own WAV bytes into std::env::temp_dir())
#[test] fn reads_pcm16_pcm24_pcm32_and_float32_ranges() // each: frames 10..20 of a ramp; values within 1/32768, 1/8388608, 1e-9, exact
#[test] fn mono_stays_mono_and_extra_channels_are_dropped() // 1 ch -> len 10; 4 ch -> 2 per frame, first two
#[test] fn end_is_clamped_to_the_file() // end 10_000 on a 100-frame file -> 90 frames from start 10
#[test] fn eight_bit_is_a_format_error()
#[test] fn missing_file_is_io_error()
// sample_mem.rs
#[test] fn alloc_is_zeroed_and_writable() // 10_000 bytes
#[test] fn locked_bytes_return_to_zero_after_drop() // lock() == Locked on Windows (else skip assertion); drop -> locked_bytes() == before
#[test] fn forced_failure_reports_the_code_and_locks_nothing() // force_lock_failure(Some(1453)); lock() == NotLocked(1453); locked_bytes unchanged; reset hook
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `cargo test --manifest-path native/organ_engine/Cargo.toml sample_`
Expected: compile errors (modules missing).

- [ ] **Step 3: Implement** both modules with the signatures and decisions above.

- [ ] **Step 4: Run all crate tests and confirm they pass**

Run: `cargo test --manifest-path native/organ_engine/Cargo.toml; cargo test --release --manifest-path native/organ_engine/Cargo.toml`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add native/organ_engine
git commit -m "feat(engine): sample memory with VirtualLock accounting and WAV range reader"
```

---

### Task 2: `SampleSource`: cubic playback, loop, phase-aligned release crossfade

**Model:** implementer Fable 5.2; reviewer Opus 5.5. This is audio-thread DSP with a state machine, unaligned packed reads and an O(1) release contract. A mistake shows up as clicks, dips or dropouts that the other tasks cannot see.

**Files:**
- Create: `native/organ_engine/src/sample.rs`, `native/organ_engine/tests/sample.rs`
- Modify: `native/organ_engine/src/source.rs` (`VoiceState.pos2: f64`, zeroed like the other fields), `src/lib.rs`, `tests/no_alloc.rs`, `tests/parallel.rs`

**Interfaces:**
- Consumes: plan 1 `Source`, `VoiceState`, `BlockCtx`, `ReleaseMode`, `Engine::add_source`; Task 1 `SampleMemory`, `LockOutcome`, `read_interleaved`, `PcmFormat`.
- Produces (`sample.rs`):

```rust
pub const SAMPLE_ATTACK_MS: f32 = 1.0;
pub const NO_RELEASE_FADE_MS: f32 = 100.0;
pub const RELEASE_XFADE_DEFAULT_MS: f32 = 30.0;   // used when the spec's value is <= 0
pub const RELEASE_XFADE_MIN_MS: f32 = 10.0; pub const RELEASE_XFADE_MAX_MS: f32 = 200.0;
pub const ALIGN_BUCKETS: usize = 32; pub const ALIGN_MAX_FRAMES: usize = 4096;
#[derive(Clone, Copy, PartialEq, Eq, Debug)] pub enum Storage { I16, I24 }
#[derive(Clone, Copy, PartialEq, Eq, Debug)] pub enum Interp { Linear, Cubic }
pub const INTERPOLATION: Interp = Interp::Cubic;
pub struct SampleParts<'a> {
    pub channels: usize,                    // 1 or 2 (the max of attack and release; mono is duplicated if the other is stereo)
    pub attack: &'a [f32],                  // interleaved, frames of the attack segment (start .. loop_end or end)
    pub loop_range: Option<(usize, usize)>, // relative to attack frame 0, end exclusive
    pub loop_xfade: usize,                  // frames, already clamped by Python
    pub release: Option<&'a [f32]>,         // interleaved, same channel count
    pub release_rate_mul: f32,              // sr_release / sr_attack
    pub release_xfade_ms: f32,              // clamped here to [MIN, MAX]; <= 0 -> DEFAULT
    pub period: Option<f32>,                // attack source frames per cycle; None = unpitched
    pub storage: Storage,
    pub lock: bool,
}
pub struct SampleSource { /* SampleMemory, channels, storage, attack: Segment, loop, release: Option<Segment>,
                             release_rate_mul, release_xfade_ms, align: Option<[u32; 2 * ALIGN_BUCKETS]>, attack_peak: f32 */ }
pub fn build_sample(parts: &SampleParts) -> Result<(SampleSource, LockOutcome), SampleError>;
impl SampleSource { pub fn with_alignment_disabled(self) -> SampleSource; }   // test-only builder method, behind #[cfg(any(test, feature = "test-hooks"))]
impl Source for SampleSource { /* below */ }
```

Algorithm (the signatures leave these open):
- **Buffer layout** (frames, interleaved, stored as `storage`): `[1 guard = copy of attack frame 0] [attack N_a] [3 guard] [1 guard = copy of release frame 0] [release N_r] [3 zero frames]`, then 8 zero pad bytes. Attack trailing guards: with a loop, copies of the (baked) frames `loop_start .. loop_start + 3`; without a loop, zeros. `Segment { base: u32 /*index of frame 0*/, len: u32 }`. `bytes()` = the allocation length.
- **Loop crossfade bake** (before storing): for `i in 0..n` (`n = loop_xfade`), `g = (i + 1) as f32 / n as f32`, `x[le - n + i] = (1 - g) * x[le - n + i] + g * x[ls - n + i]` per channel. The frame read just before the wrap then equals `x[ls - 1]`.
- **Decode:** I16 `v as f32 / 32768.0`; I24 `((u32::from_le_bytes(buf[3k..3k + 4]) << 8) as i32 >> 8) as f32 / 8388608.0`. Encode by rounding with saturation (`f32 -> i16/i24`; ±1.0 maps to the extremes).
- **Interpolation** at fractional position `p` (`i = floor(p)`, `t = p - i`), per channel, from frames `i - 1, i, i + 1, i + 2` of the segment: `c1 = 0.5*(x1 - xm1); c2 = xm1 - 2.5*x0 + 2*x1 - 0.5*x2; c3 = 0.5*(x2 - xm1) + 1.5*(x0 - x1); y = ((c3*t + c2)*t + c1)*t + x0`. `Interp::Linear` uses `x0 + (x1 - x0)*t`. Mono writes the same value to `l` and `r`.
- **State in `VoiceState`:** `pos` = attack head (f64, segment frames), `pos2` = release head, `rate` = attack advance per output frame (from `StartParams.rate`), `aux_i[0]` = phase (0 SUSTAIN, 1 XFADE, 2 RELEASE), `aux_i[1]` = crossfade frames done, `aux_i[2]` = crossfade length in output frames (0 = not yet computed). `start` sets `pos = 0`, `pos2 = 0` and phase SUSTAIN, and ignores `random`.
- **`render`**, per frame `j`: `step = rate * pitch.map_or(1.0, |p| p[j])`.
  - SUSTAIN: output the attack at `pos`; `pos += step`; with a loop, `while pos >= le { pos -= le - ls }`; without a loop, `pos >= N_a` ends the instance (return `j + 1`).
  - XFADE: if `aux_i[2] == 0`, set it to `max(1, round(release_xfade_ms * ctx.sample_rate / 1000))`. `g = (aux_i[1] + 1) / aux_i[2]`; output `(1 - g) * attack(pos) + g * release(pos2)`; advance both heads (`pos2 += step * release_rate_mul`, and wrap the attack as in SUSTAIN). When `aux_i[1] == aux_i[2]`, go to RELEASE. `pos2 >= N_r` ends the instance.
  - RELEASE: output `release(pos2)`; advance; `pos2 >= N_r` ends the instance.
  - It returns `frames` while the instance is alive, else the number of frames written (plan 1 frees the slot).
- **`release_mode()`**: `Source` when there is a release segment, else `Ramp { ms: NO_RELEASE_FADE_MS }`. **`attack_ms()`** = `SAMPLE_ATTACK_MS`.
- **`release(v)`** (O(1), no allocation): ignored unless the phase is SUSTAIN. Mono value `y0 = (l + r) / 2` at `pos`; `y1` at `pos + 1` (wrapped like the head); `slope = (y1 >= y0) as usize`; `b = clamp(floor((y0 / attack_peak + 1) / 2 * 32), 0, 31)`; `pos2 = align[slope * 32 + b] as f64` (or 0 with no table); phase XFADE, `aux_i[1] = 0`.
- **Alignment table** (built only when `period` is `Some(p)` and the release has at least `2p` frames): region `R = min(ceil(2p), N_r / 2, ALIGN_MAX_FRAMES)` frames of the release mono mix; `peak_r = max |x|` over R (if 0, no table); for `i in 0..R-1`, bucket as above with `x[i] / peak_r`, and keep the first `i` per (slope, bucket). Fill each empty bucket from the nearest filled bucket with the same slope; if a slope has none, use the other slope's table. `attack_peak` = `max |mono|` over the loop region (else the whole attack, else 1.0).

- [ ] **Step 1: Write the failing tests** in `tests/sample.rs`. Sources are built from in-memory frames with `build_sample`, wrapped in `Arc` and played through `Engine` (`threads: 1, seed: 7`, 48 kHz, gain 1, bus 0) unless stated otherwise.

```rust
#[test] fn storage_round_trip_i16_and_i24()            // ramp -1..1: decoded within 1/32768 (I16) and 1/8388608 (I24); last frame read without overrun
#[test] fn cubic_playback_of_a_sine_at_half_rate()     // attack = 1000 Hz sine amp 0.5, 48000 frames, loop of exactly 40 cycles; rate 0.5:
                                                       // after 0.1 s output == 0.5*sin(2π*500*t + φ) within 1e-3 (fit φ from the first zero crossing)
#[test] fn seamless_loop_has_no_step()                 // 440 Hz loop of whole cycles; over 3 loop passes max |Δx| <= 1.05 * 0.5 * 2π*440/48000
#[test] fn loop_crossfade_bake_removes_a_discontinuity() // loop end half a cycle off: loop_xfade 0 -> max |Δx| > 0.5; loop_xfade 480 -> max |Δx| <= 2 * the seamless value
#[test] fn release_crossfade_has_no_dip_at_any_loop_position()
    // attack 440 Hz amp 0.5 (loop whole cycles); release = 440 Hz amp 0.5 phase-shifted by π, flat for 50 ms then exp decay τ = 0.3 s; period = 48000/440
    // for 16 key-up times spread over one period: rms over every 1 ms window from key-up to key-up + 30 ms >= 0.9 * sustain rms
    // same with .with_alignment_disabled(): at least one key-up time gives a window < 0.5 * sustain rms (the test is sensitive)
#[test] fn release_crossfade_has_no_click()            // same setup: max |Δx| from key-up to +40 ms <= 1.2 * sustain max |Δx|
#[test] fn release_plays_to_its_end_then_frees_the_slot() // release 4800 frames, rate 1: stats().active == 0 within key-up + 30 ms + 4800 frames + one block
#[test] fn layer_without_release_ramps_out()           // release None: release_mode is Ramp{100}; silent and freed 100 ms + one block after key-up
#[test] fn attack_without_loop_ends_while_held()       // 2400 frames, no loop: active == 0 after 2400 frames + one block, no release()
#[test] fn pitch_buffer_scales_both_heads()            // unit test in sample.rs: render with pitch [2.0; n] advances pos by 2*rate per frame, and pos2 by 2*rate*release_rate_mul in XFADE
#[test] fn mono_release_with_stereo_attack_is_duplicated() // channels 2; release from mono frames: L == R during RELEASE
#[test] fn unpitched_layer_starts_the_release_at_zero() // period None: after release(), pos2 == 0
#[test] fn release_during_attack_before_the_loop_is_aligned() // key-up at 10 ms (before loop start): no dip as above
#[test] fn locked_flag_follows_the_lock_request()      // lock false -> NotRequested; force_lock_failure(Some(5)) + lock true -> NotLocked(5), source still plays
// tests/no_alloc.rs
#[test] fn render_sample_sources_does_not_allocate_or_free() // 300 sample instances (I16 and I24, loops, releases), 150 key-ups inside the counted window, loop wraps, crossfades, mass release; same COUNTING window and assertions as plan 1
// tests/parallel.rs
#[test] #[ignore] fn perf_2000_sample_instances_with_mass_release()
    // release build; 200 I24 stereo sources of 96000 frames (loop 24000..96000), 2000 instances, rates 0.9..1.1; 2000 blocks of 512;
    // at block 1000 release all 2000: prints p50/p99/max render_ns; asserts p99 < 0.5 * 10.667 ms and max < 10.667 ms (8 cores, threads 0)
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `cargo test --manifest-path native/organ_engine/Cargo.toml --test sample`
Expected: compile errors (`build_sample` not found).

- [ ] **Step 3: Implement** `sample.rs`, the `VoiceState.pos2` field and the module registration.

- [ ] **Step 4: Run all crate tests and the perf test**

Run: `cargo test --release --manifest-path native/organ_engine/Cargo.toml; cargo test --release --manifest-path native/organ_engine/Cargo.toml -- --ignored --nocapture perf_2000_sample`
Expected: all pass. The perf line prints p99; record it in the commit message. If the perf assertion fails with `Cubic`, rerun with `Linear`. If `Linear` passes, keep `Linear` and say so in the task report (the controller asks the user); if both fail, stop and report.

- [ ] **Step 5: Commit**

```bash
git add native/organ_engine
git commit -m "feat(engine): sample source with cubic playback, baked loop crossfade and phase-aligned release"
```

---

### Task 3: `Engine.add_sample` binding

**Model:** implementer Sonnet 5.5; reviewer Opus 5.5. The binding is a thin layer, but GIL release, dict extraction and error mapping are easy to get subtly wrong.

**Files:**
- Modify: `native/organ_engine/src/py.rs`, `src/lib.rs` (`API_VERSION` + 1), `sound/native.py` (`REQUIRED_API_VERSION` + 1)
- Test: `tests/sound/test_native_sampler.py`

**Interfaces:**
- Consumes: Task 1 `PcmFormat`, `read_interleaved`, `locked_bytes`, `force_lock_failure`; Task 2 `build_sample`.
- Produces (Python module `organ_engine`):

```python
SAMPLE_STORAGE_BITS: tuple[int, int]  # (16, 24)
def locked_bytes() -> int
def _force_lock_failure(code: int | None) -> None     # test hook (Task 1)
class Engine:
    def add_sample(self, spec: dict) -> tuple[int, int, bool, int]
        # -> (source_id, bytes, locked, lock_error_code); code 0 when locked or not requested
```
`spec` keys (all required; `None` where noted): `attack_path: str`, `attack_format: tuple[int, int, int, bool, int, int]` (`data_offset, channels, bits, float, block_align, frames`), `attack_start: int`, `attack_end: int` (exclusive), `loop_start: int | None`, `loop_end: int | None` (absolute file frames, end exclusive), `loop_xfade: int`, `release_path: str | None`, `release_format: tuple | None`, `release_start: int`, `release_end: int`, `release_rate_mul: float`, `release_xfade_ms: float`, `period: float | None`, `storage_bits: int`, `lock: bool`. Extract them with a `#[derive(FromPyObject)] #[pyo3(from_item_all)]` struct.

Decisions:
- The GIL is held only for extraction. Reading, conversion, `build_sample` and `Engine::add_source` all run inside `py.allow_threads` / `py.detach` (whichever the locked pyo3 provides). Loop positions become relative to `attack_start`.
- Errors: `SampleError::Io` -> `OSError`, `Format` and a bad spec (`loop_end <= loop_start`, a loop outside `[attack_start, attack_end]`, `storage_bits` not 16/24, channels 0) -> `ValueError`, `Alloc` -> `MemoryError`, `EngineError::TooManySources` -> `RuntimeError("too many sources")`. Nothing is leaked on any error: the memory drops before the call returns.

- [ ] **Step 1: Write the failing tests** in `tests/sound/test_native_sampler.py` (`native` fixture; WAVs written with `tests.voicelib.builders.write_wav`, headers with `voicelib.read_wav_info`)

```python
def _spec(info, path, **over) -> dict  # helper: whole file as attack, its loop, no release, 16 bit, lock False
def test_constants(native):                    # native.SAMPLE_STORAGE_BITS == (16, 24); API_VERSION == sound.native.REQUIRED_API_VERSION
def test_add_sample_plays_the_file_pitch(native, tmp_path):
    # 440 Hz mono 24-bit, 48000 frames, loop of whole cycles; add_sample -> start(1, sid, 0, 1.0, 1.0); render 1 s:
    # rfft peak of out[:, 0] at 440 Hz; L == R
def test_bytes_match_the_layout(native, tmp_path):
    # stereo 16 bit, attack 1000 frames + release 500 frames:
    # bytes == round_up_4k((1 + 1000 + 3 + 1 + 500 + 3) * 2 * 2 + 8); 24 bit: * 3 instead of * 2
def test_add_sample_releases_the_gil(native, tmp_path):  # a counter thread advances while 8 add_sample calls on a 20 MB file run
def test_bad_spec_raises_value_error(native, tmp_path):  # loop_end before loop_start; storage_bits 20; attack_format channels 0
def test_missing_file_raises_os_error(native, tmp_path)
def test_lock_failure_is_reported_not_raised(native, tmp_path):
    native._force_lock_failure(1453)
    try: sid, size, locked, code = engine.add_sample({**spec, "lock": True})
    finally: native._force_lock_failure(None)
    assert (locked, code) == (False, 1453) and sid >= 0
def test_locked_bytes_return_after_remove_and_flush(native, tmp_path):
    # lock True (skip if locked is False on this machine); remove_source; render one block; flush -> locked_bytes() back to before
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python tools/build_engine.py; python -m pytest tests/sound/test_native_sampler.py -v`
Expected: FAIL (`AttributeError: 'Engine' object has no attribute 'add_sample'`).

- [ ] **Step 3: Implement** the binding, the constants and the version bump.

- [ ] **Step 4: Rebuild and run the engine tests**

Run: `python tools/build_engine.py; python -m pytest tests/sound -q`
Expected: all pass. `test_installed_build_matches_sources` passes.

- [ ] **Step 5: Commit**

```bash
git add native/organ_engine sound/native.py tests/sound/test_native_sampler.py
git commit -m "feat(engine): add_sample binding with GIL-free file loading"
```

---

### Task 4: Playback rate, gain and sampler protocol messages

**Model:** implementer Sonnet 5.5; reviewer Sonnet 5.5. A small pure module whose numbers come from the plan 3 rules, plus plain dataclasses.

**Files:**
- Create: `sound/sample_pitch.py`
- Modify: `sound/protocol.py`
- Test: `tests/sound/test_sample_pitch.py`, `tests/sound/test_protocol_sampler.py`

**Interfaces:**
- Consumes: plan 2 `sound.tuning.Tuning` (`a4`, `temperament`, `key_cents`, `TEMPERAMENT_CENTS`); plan 3 `voicelib.SourceTuning` (`a4_hz`, `offsets_cents` relative to A, `source`).
- Produces (`sound/sample_pitch.py`, numpy-free):

```python
SAMPLER_GAIN_DB = -12.0
def playback_rate(sounding_note: int | None, file_rate: int, out_rate: int,
                  source: SourceTuning, target: Tuning, cents: float = 0.0) -> float
def layer_gain(gain_db: float, volume_db: float) -> float   # 10 ** ((gain_db + volume_db + SAMPLER_GAIN_DB) / 20)
```
Rules for `playback_rate`: `base = file_rate / out_rate * 2 ** (cents / 1200)`. If `source.source == "unknown"`, return `base`. Otherwise `a = target.a4 / source.a4_hz`. If `sounding_note is None` or `target.temperament == "original"`, return `base * a`. Otherwise `pc = sounding_note % 12` and return `base * a * 2 ** ((target.key_cents(pc + 60) - source.offsets_cents[pc]) / 1200)` (plan 2's `key_cents` is relative to A, like `offsets_cents`).
- Produces (`sound/protocol.py`):

```python
@dataclass(frozen=True)
class VoiceSample:                 # the profile's SampleVoiceRef, without Qt or organizer types
    library_voice_id: str
    rel_path: str
    volume_db: float = 0.0
    cents: float = 0.0
# VoiceAdded and VoiceChanged gain a last field: sample: VoiceSample | None = None
@dataclass(frozen=True)
class SamplerConfig:               # app -> engine; sent before FullSync and on change
    library_root: str              # absolute; "" = no library
    sample_bits: int               # 16 | 24
    memory_limit_percent: int      # 10..95
@dataclass(frozen=True)
class LoadCancel: pass             # app -> engine: stop the running load (user)
@dataclass(frozen=True)
class LoadProgress:                # engine -> app, at most every 0.1 s, plus once at each phase start
    job: int
    phase: str                     # "free" | "headers" | "samples"
    done: int
    total: int
    bytes_done: int
    bytes_total: int
@dataclass(frozen=True)
class LoadFinished:                # engine -> app; not sent for a superseded job
    job: int
    status: str                    # "ok" | "cancelled" | "refused" | "aborted" | "error"
    message: str                   # user-facing text ("" for ok/cancelled)
@dataclass(frozen=True)
class SamplerStatus:               # engine -> app, after every installed job and on mode change
    voices: tuple[tuple[int, str], ...]   # (voice_id, reason) for every sampler voice that is not fully playable
    loaded_bytes: int
    locked: bool                   # every loaded buffer is locked
    lock_warning: str | None
```
Reasons: `"loading"`, `"no-sample"`, `"missing-voice"`, `"broken-voice"`, `"missing-audio"`, `"partial"`, `"not-loaded"`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/sound/test_sample_pitch.py
EQ440 = SourceTuning(440.0, (0.0,) * 12, "measured", None, 100)
def test_same_tuning_is_the_sample_rate_ratio():      # playback_rate(69, 48000, 44100, EQ440, Tuning()) == 48000/44100
def test_a_shift_only():                              # source a4 415 -> target 440: ratio 440/415 (rel 1e-12)
def test_temperament_correction_uses_the_sounding_pitch_class():
    # source equal; target meantone4; sounding_note 64 (E): 2 ** (Tuning(440,"meantone4").key_cents(64) / 1200)
def test_mutation_uses_its_sounding_note_not_the_key():  # sounding 67 vs 60 give different factors under werckmeister3
def test_original_keeps_the_source_temperament():     # source meantone offsets, target "original" a4 440 vs source 390: ratio 440/390 exactly
def test_cents_and_unknown_source():                  # +100 cents doubles a semitone factor; source "unknown" ignores A and temperament
def test_unpitched_layer_shifts_only_a():
def test_celeste_deviation_survives():                # rate does not depend on the layer's recorded pitch (no pitch_hz parameter exists)
def test_layer_gain():                                # layer_gain(-5.0, 2.0) == 10 ** ((-5 + 2 - 12) / 20)
def test_module_is_numpy_free():                      # subprocess import -> 'numpy' not in sys.modules
# tests/sound/test_protocol_sampler.py
def test_new_messages_pickle_round_trip()
def test_voice_messages_default_to_no_sample():       # VoiceAdded(1, "P", "principal", "8").sample is None
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/sound/test_sample_pitch.py tests/sound/test_protocol_sampler.py -v`
Expected: FAIL (`ModuleNotFoundError: sound.sample_pitch`).

- [ ] **Step 3: Implement** both modules.

- [ ] **Step 4: Run** `python -m pytest tests/sound -q`. Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add sound/sample_pitch.py sound/protocol.py tests/sound/test_sample_pitch.py tests/sound/test_protocol_sampler.py
git commit -m "feat(sound): sample playback rate and gain rules; sampler protocol messages"
```

---

### Task 5: Sample specs from `.voice`, sampler voices and pipes

**Model:** implementer Sonnet 5.5; reviewer Opus 5.5. The reviewer checks frame arithmetic against the plan 3 `.voice` rules (end exclusive, loop relative to the file, the release range).

**Files:**
- Create: `sound/samples.py`, `sound/sampler_voice.py`
- Modify: `sound/native_mixer.py` (`SourceRef`), `tests/sound/fakes.py` (`FakeNativeEngine.add_sample`)
- Test: `tests/sound/test_samples.py`, `tests/sound/test_sampler_voice.py`, `tests/sound/test_native_mixer.py`, `tests/sound/conftest.py` (fixture `mini_library`)

**Interfaces:**
- Consumes: plan 3 `voicelib.Library`, `VoiceFile`, `LayerData`, `AttackData`, `ReleaseData`, `WavInfo`, `read_wav_info`, and the test builders `make_mini_set`, `run_import`, `build_preview`, `SampleSetSource`, `ImportChoices`; Task 4 `playback_rate`, `layer_gain`, `VoiceSample`; plan 1 `Layer`, `register_uploader`, `NativeMixer`.
- Produces (`sound/samples.py`):

```python
LOOP_XFADE_MAX_MS = 100.0
@dataclass(frozen=True)
class SampleSpec:                       # hashable: it is the bank key (Task 6)
    attack_path: str                    # absolute
    attack_format: tuple[int, int, int, bool, int, int]   # data_offset, channels, bits, float, block_align, frames
    attack_start: int
    attack_end: int                     # loop end (exclusive) when looped, else AttackData.end
    loop_start: int | None
    loop_end: int | None
    loop_xfade: int
    release_path: str | None
    release_format: tuple[int, int, int, bool, int, int] | None
    release_start: int
    release_end: int
    release_rate_mul: float
    release_xfade_ms: float             # ReleaseData.crossfade_ms or 0.0 (Rust applies the default and the clamp)
    period: float | None                # file_rate / pitch_hz when sounding_note is set and pitch_hz > 0
    storage_bits: int
    def channels(self) -> int                  # max(min(attack ch, 2), min(release ch, 2))
    def estimated_bytes(self) -> int           # 4096-rounded ((1 + Na + 3 + 1 + Nr + 3) * channels * bits/8 + 8); Nr = 0 without release
    def to_native(self, lock: bool) -> dict    # the Task 3 dict
@dataclass(frozen=True)
class SourceRef:                        # a preloaded engine source; NativeMixer never uploads or removes it
    source_id: int
@dataclass(frozen=True)
class LayerPlan:
    spec: SampleSpec
    file_rate: int
    sounding_note: int | None
    gain_db: float
@dataclass(frozen=True)
class VoicePlan:
    keys: dict[int, tuple[LayerPlan, ...]]     # keys with no usable layer are left out
    source_tuning: SourceTuning
    problem: str | None                        # None | "partial" | "missing-audio"
def plan_voice(voice: VoiceFile, rel_path: str, library: Library, storage_bits: int,
               header: Callable[[Path], WavInfo] = read_wav_info) -> VoicePlan
```
Rules for `plan_voice`: the attack file is `library.audio_path(rel_path, layer.attack.file)`. With `attack.loop = (ls, le)`: `attack_end = le`, `loop_start, loop_end = ls, le`, and `loop_xfade = min(round(min(max(loop_crossfade_ms or 0, 0), LOOP_XFADE_MAX_MS) * rate / 1000), ls - attack.start, (le - ls) // 2)`. Without a loop: `attack_end = attack.end`, no loop, `loop_xfade = 0`. The release (if any) has its own header, `release_rate_mul = release_rate / attack_rate`. A layer whose attack header fails (missing, `OSError`, `UnsupportedAudio`) is dropped. A failed release header keeps the layer without its release. `problem` is `"missing-audio"` when no key is left, `"partial"` when any layer was dropped, else `None`. `header` results are cached per path within one call.
- Produces (`sound/sampler_voice.py`):

```python
@dataclass(frozen=True)
class LoadedLayer: source_id: int; file_rate: int; sounding_note: int | None; gain_db: float
@dataclass(frozen=True)
class LoadedVoice: keys: dict[int, tuple[LoadedLayer, ...]]; source_tuning: SourceTuning
class SampledPipe:
    mixer_gain = 1.0                    # SoundEngineCore passes this instead of DEFAULT_GAIN (Task 7)
    def __init__(self, note: int, layers: tuple[Layer, ...]) -> None   # audible = bool(layers)
    def layers(self) -> tuple[Layer, ...]
class SamplerVoice:                     # same surface the core uses on sound.voice.Voice
    def __init__(self, voice_id: int, name: str, loaded: LoadedVoice, sample: VoiceSample,
                 sample_rate: int, tuning: Tuning) -> None
    def pipe(self, note: int) -> SampledPipe     # cached per note; Layer(SourceRef(id) key, build=lambda: SourceRef(id), rate=playback_rate(...), gain=layer_gain(...), pan=0.0)
    def set_sample_rate(self, rate: int) -> None # drops the pipe cache
    def set_tuning(self, tuning: Tuning) -> None # drops the pipe cache
    def set_adjust(self, volume_db: float, cents: float) -> None   # drops the pipe cache
    def update(self, **_ignored) -> None         # name/type/footage do not change a sampled voice
class SilentVoice:                      # a sampler-mode voice with no playable samples
    def pipe(self, note: int) -> SampledPipe     # no layers (inaudible)
    # set_sample_rate / set_tuning / set_adjust / update: no-ops
```
- Produces (`sound/native_mixer.py`): `register_uploader(SourceRef, lambda engine, d: d.source_id)`. `NativeMixer` records a source id as its own (removed in `close()`) only when the data type is not `SourceRef`.
- Produces (`tests/sound/fakes.py`): `FakeNativeEngine.add_sample(spec) -> tuple[int, int, bool, int]` records `("add_sample", spec)`. It returns ids from the same counter as `add_table`, `bytes = SampleSpec`-equivalent `estimated_bytes` computed from the dict, `locked = spec["lock"] and fake.lock_code is None`, and `code = fake.lock_code or 0`. `fake.fail_paths: set[str]` raises `OSError` for those attack paths. `fake.source_bytes` keeps the sum of live sources (it drops on `remove_source` followed by `flush`), and `stats().source_bytes` reports it.
- Fixture `mini_library` (in `tests/sound/conftest.py`): `make_mini_set(tmp_path / "set")`, then `build_preview` and `run_import` of every selected stop into `Library(tmp_path / "library")`. It returns `SimpleNamespace(library, refs: dict[name, VoiceRef], set)`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/sound/test_samples.py (mini_library)
def test_principal_layer_spec_matches_the_voice_file(mini_library):
    # Principal 8 key 36: attack_end == loop_end == 4800, loop_start == 1000, attack_format from read_wav_info,
    # release present, release_rate_mul == 1.0, period == 48000 / layer.pitch_hz, storage_bits as asked
def test_loop_xfade_is_clamped(mini_library):       # voice edited (Library.save_voice) with loop_crossfade_ms 500 -> loop_xfade == min(4800 (100 ms), 1000, 1900)
def test_layers_shared_by_two_voices_have_equal_specs(mini_library):  # Octave 4 key 36 spec == Principal 8 key 48 spec (same file and range)
def test_missing_attack_file_drops_the_layer_and_marks_partial(mini_library)
def test_all_files_missing_is_missing_audio(mini_library)
def test_estimated_bytes_layout():                  # hand-built spec: stereo, 16 bit, 1000 + 500 frames -> 4096-rounded (1508 * 4 + 8)
def test_to_native_has_every_key_the_engine_reads() # set(spec.to_native(True)) == the Task 3 key set
# tests/sound/test_sampler_voice.py
def test_pipe_layers_carry_rate_gain_and_source_ref(): # LoadedVoice with 2 layers on key 60; rate == playback_rate(...), gain == layer_gain(gain_db, volume_db)
def test_keys_outside_the_compass_are_inaudible():
def test_tuning_and_rate_changes_recompute_without_new_sources():  # source ids unchanged; rates change
def test_adjust_changes_gain_and_cents():
def test_silent_voice_is_always_inaudible():
# tests/sound/test_native_mixer.py (FakeNativeEngine)
def test_source_refs_are_neither_uploaded_nor_removed():  # note_on with a SourceRef layer -> start uses that id; close() -> no remove_source for it
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/sound/test_samples.py tests/sound/test_sampler_voice.py tests/sound/test_native_mixer.py -v`
Expected: FAIL (`ModuleNotFoundError: sound.samples`).

- [ ] **Step 3: Implement** the modules, the uploader, the fake and the fixture.

- [ ] **Step 4: Run** `python -m pytest tests/sound -q`. Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add sound tests/sound
git commit -m "feat(sound): sample specs from .voice files, sampler voices and preloaded source refs"
```

---

### Task 6: `SampleLoader`: jobs, bank, RAM estimate and abort, cancel, locking warning

**Model:** implementer Opus 5.5; reviewer Fable 5.2. A coordinator thread, a worker pool, cancel and supersede, and memory accounting in which every exit path must free exactly the right sources. A mistake there leaks gigabytes or frees a source that is still playing.

**Files:**
- Create: `sound/sample_loader.py`
- Modify: `tests/sound/fakes.py` (`FakeProbe`)
- Test: `tests/sound/test_sample_loader.py`

**Interfaces:**
- Consumes: Task 5 `plan_voice`, `SampleSpec`, `VoicePlan`, `LoadedVoice`, `LoadedLayer`; Task 4 `SamplerConfig`, `VoiceSample`, `LoadProgress`, `LoadFinished`; plan 3 `Library`, `VoiceFormatError`; plan 1 `Engine.remove_source`, `flush`, `stats`.
- Produces:

```python
LOAD_THREADS = 4
MAX_IN_FLIGHT = 8
PROGRESS_INTERVAL = 0.1
MEMORY_CHECK_INTERVAL = 0.05
FREE_WAIT_S = 3.0
class MemoryProbe(Protocol):
    def total(self) -> int: ...
    def available(self) -> int: ...
class PsutilProbe:                 # imports psutil lazily; virtual_memory().total / .available
@dataclass(frozen=True)
class LoadJob:
    job_id: int
    voices: dict[int, VoiceSample]          # every sampler voice that has a ref (the full desired set)
    config: SamplerConfig
@dataclass(frozen=True)
class SamplesLoaded:                         # loader -> core (engine-internal event, not in the protocol)
    job_id: int
    voices: dict[int, LoadedVoice]           # every voice whose layers are all in the bank now
    reasons: dict[int, str]                  # voice_id -> reason (Task 4 reasons) for the rest, and "partial"
    loaded_bytes: int
    locked: bool
    lock_warning: str | None
class SampleLoader:
    def __init__(self, engine, events: Callable[[object], None], report: Callable[[object], None],
                 probe: MemoryProbe | None = None, threads: int = LOAD_THREADS,
                 library_factory: Callable[[Path], Library] = Library) -> None   # starts the coordinator thread
    def submit(self, job: LoadJob) -> None     # any thread; a queued older job is replaced
    def cancel(self) -> None                   # user cancel of the running job
    def stop(self, timeout: float = 2.0) -> None  # cancel, join the coordinator and the pool; the bank stays (engine.close frees it)
```

Job algorithm (coordinator thread; the bank is `dict[SampleSpec, BankEntry(source_id, bytes, locked)]`, touched only here):
1. **Resolve.** `library = library_factory(Path(config.library_root))` (no root -> every voice `"missing-voice"`). Build the index `{ref.voice_id: ref}` from `library.voices()`. For each voice: by `library_voice_id`, else by `rel_path`. Not found -> `"missing-voice"`; `VoiceFormatError`/`OSError` while loading the `.voice` -> `"broken-voice"`. Then `plan_voice(..., config.sample_bits)` (phase `"headers"`: progress over voices, cancel checked between voices). `problem` -> that reason.
2. **Free first.** Every bank entry whose spec no plan needs: `engine.remove_source(id)`, then drop it from the bank. Then, while `engine.stats().source_bytes > sum(bytes of the bank)` and less than `FREE_WAIT_S` has passed: `engine.flush()`, sleep 0.02 s (phase `"free"`).
3. **Estimate.** `new = distinct needed specs not in the bank`; `estimate = sum(spec.estimated_bytes())`; `limit = total * percent / 100`. If `total - available + estimate > limit`: send `LoadFinished(job, "refused", message)` with `need = estimate`, `room = max(0, limit - (total - available))` in GB with one decimal: `f"Not loaded: these samples need {need:.1f} GB, but only {room:.1f} GB fit under the {percent} % RAM limit."`. Then install (step 6) with the voices that need new specs marked `"not-loaded"`.
4. **Load.** Submit `engine.add_sample(spec.to_native(lock=True))` to the pool, at most `MAX_IN_FLIGHT` pending, in plan order. On each completion, add the entry to the bank and to `job_new`, send progress (phase `"samples"`, files and bytes), and run a memory check (rate-limited to `MEMORY_CHECK_INTERVAL`): `total - available > limit` -> abort. The first result with `locked == False and code != 0` sets `lock_warning = f"Samples are not locked in RAM (Windows error {code}); Windows may page them out, which can cause dropouts."`. Between submissions, check: user cancel -> `"cancelled"`; a newer job queued -> superseded; abort -> `"aborted"`. An exception from `add_sample`: `MemoryError` -> abort with `"error"`; `OSError`/`ValueError` -> the voices using that spec lose the layer (`"partial"`, or `"missing-audio"` when no layer is left), and loading continues.
5. **Stop paths.** Superseded: wait for in-flight work, keep `job_new` in the bank, send nothing, and start the newer job. Cancelled, aborted or error: wait for in-flight work, `remove_source` every id in `job_new` and remove those entries from the bank, then send `LoadFinished(job, status, message)`. Messages: aborted `f"Loading stopped: system RAM use passed the {percent} % limit. The samples loaded by this attempt were freed."`; error `f"Loading failed: {exc}"`; cancelled `""`.
6. **Install.** `events(SamplesLoaded(...))` with every voice whose layers' specs are all in the bank now (`LoadedVoice` from `LayerPlan`s and bank ids), the reasons for the rest (`"not-loaded"` for voices left unloaded by a refusal, cancel or abort), `loaded_bytes = sum(bank bytes)`, `locked = all(entry.locked)` (True for an empty bank), and `lock_warning`. On success, send `LoadFinished(job, "ok", "")`. Progress messages go through `report` (the main thread is the only outbox writer).

- [ ] **Step 1: Write the failing tests** in `tests/sound/test_sample_loader.py` (`FakeNativeEngine`, `FakeProbe(total, available)` whose `available` can be scripted per call, `mini_library`; `events`/`report` append to lists; a helper `run(job)` submits and waits for `SamplesLoaded` with `tests.fakes.wait_until`)

```python
def test_loads_every_voice_reports_progress_then_ok(mini_library)
    # all voices of the import: SamplesLoaded.voices has them; reports end with LoadFinished(1, "ok", ""); LoadProgress phases seen in order headers, samples
def test_shared_ranges_load_once(mini_library)        # add_sample count == number of distinct specs
def test_unchanged_set_loads_nothing(mini_library)    # same job twice -> no add_sample in the second
def test_frees_unneeded_before_estimating(mini_library):
    # job A (Principal), then job B (Trompette): the first remove_source call comes before B's first add_sample,
    # and the probe's available() read for B's estimate happens after the source_bytes wait
def test_refuses_when_the_estimate_exceeds_the_limit(mini_library):
    # FakeProbe(total=1000 MB, available=300 MB), limit 75: no add_sample; LoadFinished "refused" with "GB" in message; reasons all "not-loaded"
def test_limit_crossed_during_load_aborts_and_frees(mini_library):
    # available drops below the limit after the 2nd completion: status "aborted"; every id added by this job removed; bank empty;
    # voices "not-loaded"; earlier loaded voices from a previous job keep playing (in SamplesLoaded.voices)
def test_user_cancel_frees_new_sources_and_keeps_old(mini_library)
def test_new_job_supersedes_running_job_without_freeing_shared(mini_library):
    # job A blocked in add_sample (fake gate); submit B sharing specs with A; release gate: no LoadFinished for A; specs shared by B not removed and not reloaded
def test_missing_and_broken_library_voices_are_reported(mini_library):
    # ref with unknown id and wrong path -> "missing-voice"; a .voice rewritten with "version": 99 -> "broken-voice";
    # a deleted attack file -> "partial"; all files of a voice deleted -> "missing-audio"
def test_resolves_by_id_first_then_by_path(mini_library)   # right id + stale path -> found; unknown id + right path -> found
def test_lock_failure_is_a_warning(mini_library):       # fake.lock_code = 1453: SamplesLoaded.locked False, lock_warning contains "1453", status "ok"
def test_storage_bits_change_reloads_everything(mini_library)  # same voices, bits 24: every old id removed, every spec reloaded with storage_bits 24
def test_add_sample_os_error_drops_the_layer_and_continues(mini_library)
def test_memory_error_aborts_with_error(mini_library)
def test_stop_joins_threads_quickly(mini_library)       # stop() during a gated load returns within 2 s
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/sound/test_sample_loader.py -v`
Expected: FAIL (`ModuleNotFoundError: sound.sample_loader`).

- [ ] **Step 3: Implement** `sound/sample_loader.py` and `FakeProbe`.

- [ ] **Step 4: Run** `python -m pytest tests/sound -q`. Expected: PASS, with no thread left alive after the module (add an autouse fixture that asserts `threading.active_count()` returns to its starting value).

- [ ] **Step 5: Commit**

```bash
git add sound/sample_loader.py tests/sound
git commit -m "feat(sound): background sample loader with RAM estimate, abort, cancel and free-first"
```

---

### Task 7: Core sampler mode and engine process wiring

**Model:** implementer Opus 5.5; reviewer Opus 5.5. The thread boundaries (control, loader, main, audio) and the order of mixer replacement against loaded samples decide whether notes survive and whether memory is freed.

**Files:**
- Modify: `sound/core.py`, `sound/process.py`, `tests/sound/fakes.py` (`RecordingLoader`)
- Test: `tests/sound/test_core_sampler.py`, `tests/sound/test_process.py`

**Interfaces:**
- Consumes: Tasks 4-6; plan 2 `SoundEngineCore.mode`, `tuning`, `_install_mixer`, `FullSync.mode`, `TuningChanged`; plan 1 process thread model.
- Produces (`sound/core.py`):
  - `SoundEngineCore(mixer_factory, sampler: SampleLoader | None = None, report: Callable[[object], None] | None = None)`.
  - The core keeps `_samples: dict[int, VoiceSample | None]` from every `VoiceAdded`/`VoiceChanged` in every mode, `_config: SamplerConfig` (default `SamplerConfig("", 16, 75)`), `_job_id` and `_pending_job: bool`.
  - In `mode == "sampler"`, `_voices[vid]` is a `SamplerVoice` (installed) or a `SilentVoice`. Voices are built from the latest `SamplesLoaded`. Every change that alters the desired set (FullSync into sampler, a `VoiceAdded`/`VoiceRemoved`, a `VoiceChanged` whose `(library_voice_id, rel_path)` changed, a `SamplerConfig` whose `library_root` or `sample_bits` changed) sets `_pending_job`. A `VoiceChanged` that changes only `volume_db`/`cents` calls `set_adjust` and restarts that voice's sounding keys, with no job.
  - `flush_pending() -> None`: if `_pending_job` and a sampler exists, submit `LoadJob(next id, {vid: s for vid, s in _samples.items() if s and vid in voices}, _config)`, then `report(SamplerStatus(...))` with `"loading"` for every voice not yet installed with this ref, and `"no-sample"` for voices without one. A voice whose ref changed becomes `SilentVoice` until the result arrives.
  - `SamplesLoaded` handler: ignored unless `job_id == _job_id`. Otherwise install `SamplerVoice`s (name, `sample_rate`, `tuning` and the voice's `VoiceSample`), set the others to `SilentVoice`, `_sync()` (held notes start), and `report(SamplerStatus(...))`.
  - `LoadCancel` -> `sampler.cancel()`. `SamplerConfig` -> store; `memory_limit_percent` alone triggers no job.
  - Leaving sampler mode (a FullSync with another mode) submits `LoadJob(next id, {}, _config)`, which frees the whole bank, and reports `SamplerStatus((), 0, True, None)`.
  - `_start` passes `gain=getattr(pipe, "mixer_gain", DEFAULT_GAIN)` to `note_on`.
  - `set_tuning`/`set_sample_rate` on every voice remain plan 2's path; sampler voices only recompute rates.
- Produces (`sound/process.py`):
  - `report_queue: queue.SimpleQueue`. The main thread drains it on every loop turn and sends each message to the outbox (it stays the only outbox writer). `events_queue: queue.SimpleQueue`. The control thread drains it into `core.handle` after every inbox message and on every `poll` timeout (the poll timeout drops to 0.05 s). It calls `core.flush_pending()` whenever `inbox.poll(0)` is false.
  - `SampleLoader(engine, events_queue.put, report_queue.put)` is created after the engine and before the core. It is passed to the core.
  - Idle pump: already provided by plan 1 Task 7 (index C4: `IDLE_PUMP_FRAMES = 256`, discarded buffer, then `engine.flush()`, at most every 50 ms while no stream is open, main thread). Do not add a second one; only check that the loader's `remove_source` calls are drained by it.
  - Shutdown order: stop the control thread, close the backend, `loader.stop()`, `engine.close()`.
- Produces (`tests/sound/fakes.py`): `RecordingLoader` with `jobs: list[LoadJob]`, `cancels: int`, `submit`, `cancel`, `stop`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/sound/test_core_sampler.py (RecordingMixer, RecordingLoader, reports list)
def _full_sync(mode="sampler", samples={1: VoiceSample("lib-a", "imp/a.voice")}) -> FullSync
def test_full_sync_in_sampler_mode_submits_one_job_after_flush():
    # handle(FullSync) -> no job yet; flush_pending() -> one LoadJob with voices {1: ...}; SamplerStatus with (1, "loading")
def test_voice_is_silent_until_its_samples_arrive():   # hold note 60; no note_on before SamplesLoaded; after it, note_on with SampledPipe, gain 1.0
def test_stale_results_are_ignored():                  # SamplesLoaded(job 1) after job 2 was submitted -> nothing installed
def test_volume_and_cents_change_needs_no_job():       # VoiceChanged same ids, volume 3.0 -> no new job; held key restarted with the new gain
def test_ref_change_submits_a_job_and_silences_the_voice()
def test_tuning_change_recomputes_rates_without_a_job(): # TuningChanged(415.0, "equal") -> no job; new mixer note_on rate scaled by 415/440
def test_sample_rate_change_keeps_samples():           # SettingsChanged new rate -> no job; rate uses the new out rate
def test_mode_switch_to_synth_frees_the_bank():        # FullSync(mode "synth") -> LoadJob with voices {}; SamplerStatus((), 0, True, None)
def test_voices_without_ref_are_reported_no_sample()
def test_config_bits_change_resubmits_and_limit_change_does_not()
def test_load_cancel_reaches_the_loader()
def test_synth_mode_ignores_sample_refs()              # FullSync synth with refs -> no job; synth pipes as before
# tests/sound/test_process.py (additions; fake backend, make_fake_engine)
def test_loader_reports_reach_the_outbox():            # a fake loader that reports LoadProgress -> received by the app side
def test_idle_pump_frees_loader_sources_while_the_stream_is_closed():
    # backend fails to open; a LoadJob {} after a loaded job -> fake engine records remove_source then flush from the main thread within 0.5 s
    # (plan 1's test_idle_pump_drains_commands_while_the_stream_is_closed / test_no_idle_pump_while_the_stream_is_open must stay green)
def test_shutdown_stops_the_loader_before_closing_the_engine()
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/sound/test_core_sampler.py tests/sound/test_process.py -v`
Expected: the new tests FAIL.

- [ ] **Step 3: Implement** the core and process changes.

- [ ] **Step 4: Run** `python -m pytest tests/sound -q`. Expected: PASS, including the slow spawned-process tests.

- [ ] **Step 5: Commit**

```bash
git add sound tests/sound
git commit -m "feat(sound): sampler mode in the engine core, loader wiring and idle command pump"
```

---

### Task 8: Profile model: sample reference, version 4, Sampler selectable

**Model:** implementer Sonnet 5.5; reviewer Sonnet 5.5. Additive model fields with the existing serialization and validation patterns.

**Files:**
- Create: `organizer/models/sample_ref.py`
- Modify: `organizer/models/organ_objects.py`, `organizer/models/__init__.py` (re-export `SampleVoiceRef`), `organizer/models/engine_options.py`, `organizer/services/organ_components/voices.py`, `organizer/services/organ_service.py`, `organizer/services/profile_store.py`, `organizer/services/engine_mode_migration.py`, `tests/test_profiles.py` (version 4), `tests/golden/profile_tree.json`, `tests/test_engine_options.py` (`effective_engine_mode("sampler") == "sampler"` now)
- Test: `tests/test_sample_ref.py`

**Interfaces:**
- Produces (`organizer/models/sample_ref.py`, Qt-free):

```python
MIN_SAMPLE_VOLUME_DB = -40.0
MAX_SAMPLE_VOLUME_DB = 12.0
MAX_SAMPLE_CENTS = 100.0
@dataclass(frozen=True)
class SampleVoiceRef:
    library_voice_id: str          # non-empty
    rel_path: str                  # "<import folder>/<file>.voice", "/" separators, no "..", not absolute
    volume_db: float = 0.0
    cents: float = 0.0
    def __post_init__(self) -> None    # ValueError for an empty id/path, a bad path, out-of-range or non-finite numbers
    def to_dict(self) -> dict          # {"voice_id", "path", "volume_db", "cents"}
def read_sample_ref(value) -> SampleVoiceRef | None   # None for a missing or invalid value (never raises)
```
- Produces (`organ_objects.py`): `Voice.sample: SampleVoiceRef | None = None` (last field). `to_dict` writes `"sample": ref.to_dict()` only when it is set. `from_dict` reads it with `read_sample_ref(item.get("sample"))`.
- Produces: `OrganService.set_voice_sample(voice_id: int, ref: SampleVoiceRef | None) -> None` (facade -> `VoiceManager.set_voice_sample`). It raises `ValueError` for an unknown voice. It changes the model directly (no MIDI request, no canceler transition) and does not save, like `update_voice`.
- Produces: `SELECTABLE_ENGINE_MODES = ("synth", "sampler", "off")`. `ProfileStore.VERSION = 4`, `SUPPORTED_VERSIONS = (1, 2, 3, 4)`. `engine_mode_migration` accepts profile versions `(1, 2, 3, 4)` and still writes 3 for a migrated v1-v3 file (it never downgrades a v4 file).

- [ ] **Step 1: Write the failing tests** in `tests/test_sample_ref.py`

```python
def test_ref_round_trips_through_the_state():
    state = OrganState(voices={0: Voice(0, "Montre", sample=SampleVoiceRef("abc", "caen/go-montre-8.voice", -3.0, 5.0))})
    assert OrganState.from_dict(state.to_dict()).voices[0].sample == state.voices[0].sample
def test_voice_without_ref_writes_no_key():          # "sample" not in to_dict()["voices"][0]
@pytest.mark.parametrize("value", [{"voice_id": "", "path": "a/b.voice"}, {"voice_id": "x", "path": "../b.voice"},
    {"voice_id": "x", "path": "C:/b.voice"}, {"voice_id": "x", "path": "a/b.voice", "volume_db": 99},
    {"voice_id": "x", "path": "a/b.voice", "cents": float("nan")}, "text", 5])
def test_invalid_refs_load_as_none(value):           # profile still loads; voice.sample is None
def test_set_voice_sample_changes_the_model(tmp_path)   # and None clears it; unknown voice -> ValueError
def test_profile_version_is_4_and_older_versions_load(tmp_path)
def test_migration_accepts_v4_and_never_downgrades(tmp_path)
def test_sampler_is_selectable():                     # effective_engine_mode("sampler") == "sampler"
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/test_sample_ref.py -v`
Expected: FAIL (`ModuleNotFoundError: organizer.models.sample_ref`).

- [ ] **Step 3: Implement**, update `tests/test_profiles.py` and `tests/test_engine_options.py`, then regenerate the golden snapshot: `$env:ORGANIZER_UPDATE_GOLDEN=1; python -m pytest tests/test_profile_golden.py; Remove-Item Env:ORGANIZER_UPDATE_GOLDEN`. Check with `git diff tests/golden` that only hashes and sizes changed, and say so in the task report.

- [ ] **Step 4: Run the full suite**

Run: `python -m pytest -q`
Expected: only the three known failures.

- [ ] **Step 5: Commit**

```bash
git add organizer tests
git commit -m "feat: per-voice sample reference in profiles (version 4); Sampler mode selectable"
```

---

### Task 9: SoundService sampler plumbing

**Model:** implementer Sonnet 5.5; reviewer Opus 5.5. This is service wiring against fixed messages, but the message order on `Ready` and across profile switches decides whether the first load uses the right library and bits.

**Files:**
- Modify: `organizer/services/sound_service.py`
- Test: `tests/test_sound_service_sampler.py`

**Interfaces:**
- Consumes: Task 4 messages; Task 8 `Voice.sample`; plan 2 `engine_mode`, `sync_registry`, `FullSync`; plan 1 `_ready`.
- Produces (`SoundService`):
  - Constructor parameter `sampler_preferences: Callable[[], tuple[Path, int]] | None = None` returns `(library_root, memory_limit_percent)`. The default is `lambda: (voicelib.default_library_root(), 75)`.
  - `_voice_message` fills `sample=VoiceSample(ref.library_voice_id, ref.rel_path, ref.volume_db, ref.cents)` when `voice.sample` is set. A voice whose ref changed is therefore a `VoiceChanged` in `sync_structure` (the message compares unequal); `sync_structure` builds that `VoiceChanged` with `sample=added.sample` too (today it copies only id, name, type and footage).
  - `sync_sampler_config() -> None` sends `SamplerConfig(str(root.resolve()), settings.sample_bits, percent)` when it differs from the last one sent (and `_ready`). On `Ready` it is sent before `sync_registry()`'s `FullSync`. `apply_settings` calls it when `sample_bits` changed. `_sent_sampler_config` is cleared on teardown.
  - `cancel_load() -> None` sends `LoadCancel()`. `reload_samples() -> None` = `sync_registry()` (a FullSync resubmits the full set).
  - Signals: `load_progress = Signal(object)` (`LoadProgress`), `load_finished = Signal(object)` (`LoadFinished`), `sampler_status_changed = Signal()`.
  - On `SamplerStatus` it stores `_silence: dict[int, str]` and `_sampler_memory = (loaded_bytes, locked, lock_warning)`, then emits `sampler_status_changed`. Both are cleared on teardown, and on a mode change away from sampler (which also emits the signal).
  - `voice_silence(voice_id: int) -> str | None`: `None` unless `engine_mode == "sampler"`; `"no-sample"` when the model voice has no `sample`; otherwise `_silence.get(voice_id)`.
  - `sampler_memory -> tuple[int, bool, str | None]` property.

- [ ] **Step 1: Write the failing tests** in `tests/test_sound_service_sampler.py` (the existing fake-process `Setup` from `tests/test_sound_service.py`, `state.engine_mode = "sampler"`)

```python
def test_ready_sends_sampler_config_before_full_sync(setup):  # index(SamplerConfig) < index(FullSync); root is absolute
def test_voice_messages_carry_the_sample_ref(setup)           # FullSync voices[i].sample == VoiceSample(...)
def test_ref_change_is_a_voice_changed(setup)                 # set_voice_sample + sync() -> VoiceChanged with the new sample
def test_sample_bits_change_sends_a_new_config(setup)         # apply_settings(sample_bits=24) -> SamplerConfig(..., 24, ...), no restart
def test_preferences_change_resends_the_config(setup)         # provider returns a new root -> sync_sampler_config() sends; same values -> nothing
def test_load_messages_are_emitted(setup)                     # LoadProgress/LoadFinished from the process -> the signals carry them
def test_sampler_status_drives_voice_silence(setup):
    # SamplerStatus(((1, "missing-voice"),), 10, True, None) -> voice_silence(1) == "missing-voice"; voice 2 without ref -> "no-sample";
    # engine_mode "synth" -> None for both
def test_cancel_load_sends_load_cancel(setup)
def test_teardown_clears_silence_and_memory(setup)
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/test_sound_service_sampler.py -v`
Expected: FAIL.

- [ ] **Step 3: Implement** the service changes.

- [ ] **Step 4: Run the full suite**

Run: `python -m pytest -q`
Expected: only the three known failures. `tests/test_sound_entry.py` still shows that the app process imports neither numpy nor `organ_engine` (`voicelib` is numpy-free at import).

- [ ] **Step 5: Commit**

```bash
git add organizer/services/sound_service.py tests/test_sound_service_sampler.py
git commit -m "feat(sound): sample references, sampler config and load progress in the sound service"
```

---

### Task 10: UI: Engine tab, load dialog, voice menu, sample voice dialog, silent marker

**Model:** implementer Sonnet 5.5; reviewer Sonnet 5.5. Widget wiring with the existing patterns (BaseDialog, themed QSS, `_refresh` scopes).

**Files:**
- Create: `organizer/ui/dialogs/sample_load_dialog.py`, `organizer/ui/dialogs/sample_voice_dialog.py`
- Modify: `organizer/ui/panels/engine_panel.py`, `organizer/ui/panels/voices_panel.py`, `organizer/ui/main_window.py`, `organizer/styles/main.qss`, `tests/test_engine_options.py` (placeholder test: only the two import buttons are left), `tests/test_refresh_scopes.py` (`SamplerStatus` -> `Panel.VOICES`)
- Test: `tests/test_sampler_ui.py`

**Interfaces:**
- Consumes: Task 9 signals and methods; Task 8 `set_voice_sample`, `SampleVoiceRef`, ranges; plan 3 `voicelib.Library`, `VoiceRef`; plan 2 Engine tab combos.
- Produces (Engine tab):
  - `engine_sample_bits` is enabled, with tooltip "Changing it reloads every sample." A change -> `_engine_apply(sample_bits=...)`.
  - `QLabel#engine-samples`, shown only in Sampler mode, reads `f"Samples: {gb:.1f} GB in RAM, locked"`, or `f"Samples: {gb:.1f} GB in RAM, not locked"` with the lock warning as its tooltip and dynamic property `state="warning"`. It is refreshed on `sampler_status_changed`.
  - `QPushButton#engine-load-samples` "Load samples", shown only in Sampler mode, calls `sound_service.reload_samples()`.
  - `SampleLoadDialog(BaseDialog, modal=False)` with title "Loading samples", a stage label, `QProgressBar#sample-load-progress`, `QLabel#dialog-error`, and buttons "Stop loading" (`load_cancel_button`, which calls `cancel_load()`) and "Close" (hidden until a failure). `set_progress(p: LoadProgress)`: the text is `"Reading voice files..."` / `"Freeing samples..."` / `f"Loading samples: {done} / {total} files, {bytes_done/2**30:.1f} / {bytes_total/2**30:.1f} GB"`. `show_result(f: LoadFinished)`: `"ok"`/`"cancelled"` close the dialog; any other status shows `f.message` and Close. The panel opens it 300 ms after the first `LoadProgress` of a job (single-shot `QTimer`), unless that job's `LoadFinished` came first. A `LoadProgress` with a new job id resets it. A failure that arrives with the dialog closed opens it straight in its error state.
- Produces (Registers):
  - Right-click on a voice row's toggle opens a `QMenu` (`objectName "voice-menu"`) instead of the MIDI dialog. "Assign MIDI..." always opens `_open_midi_assignment`. "Sample voice..." appears only when `sound_service.engine_mode == "sampler"` and opens `SampleVoiceDialog`. Its hook is `VoicesPanel._voice_menu_actions(voice) -> list[tuple[str, Callable[[], None]]]`, which plan 7 extends with synth items. Other assignable widgets keep `_make_midi_assignable`.
  - `SampleVoiceDialog(BaseDialog)`: `QLineEdit#sample-voice-filter`; `QListWidget#sample-voice-list`, whose first item is "(none)", then `f"{ref.name} {ref.footage or ''}' - {ref.import_name}"` from `Library(root).voices()[0]` sorted by import, then name, with `ref` as item data; `QDoubleSpinBox#sample-voice-volume` (dB, range from Task 8, step 0.5); `QDoubleSpinBox#sample-voice-cents` (step 1). The filter matches name and import case-insensitively. The current ref is preselected (by id, else path). A missing current voice shows as the item "(missing) <rel_path>". `result_ref() -> SampleVoiceRef | None`. If the library folder does not exist, the list shows "(none)" and a label `"No library at <root>."`. Accept -> `_perform(lambda: organ_service.set_voice_sample(id, ref))`, then `_refresh(Panel.VOICES)` (the refresh's `_refresh_non_ui` sends `VoiceChanged`).
  - Silent marker: in `_voice_row`, when `sound_service.voice_silence(voice.voice_id)` is not `None`, a `QLabel#voice-silent` with dynamic property `kind` (`"info"` for `"loading"`, `"warning"` otherwise), a short text and the long text as tooltip:

| Reason | Short | Tooltip |
|---|---|---|
| `loading` | Loading... | Its samples are being loaded. |
| `no-sample` | No samples | Choose a library voice: right-click, Sample voice... |
| `missing-voice` | Silent | The library voice was not found (moved or deleted). |
| `broken-voice` | Silent | The library voice file cannot be read. |
| `missing-audio` | Silent | Its audio files are missing from the library. |
| `partial` | Partial | Some of its audio files are missing; the rest plays. |
| `not-loaded` | Silent | Not loaded (stopped, or over the RAM limit). Use Engine > Load samples. |

  - `MainWindow`: `SoundService(..., sampler_preferences=self._sampler_preferences)`; `_ui_settings_or_default() -> UiSettings` (used by `_open_preferences` too); `_sampler_preferences() -> tuple[Path, int]` = `(s.library_directory, s.memory_limit_percent)`. After `PreferencesDialog` closes: `sound_service.sync_sampler_config()`. `sampler_status_changed` -> `_refresh(Panel.VOICES, Panel.ENGINE)`. The engine mode combo change (plan 2) also refreshes `Panel.VOICES` (the markers depend on the mode).
  - QSS (`main.qss`): `QLabel#voice-silent[kind="warning"] { color: {{warning}}; }`, `QLabel#voice-silent[kind="info"] { color: {{text_secondary}}; }`, `QLabel#engine-samples[state="warning"] { color: {{warning}}; }`.

- [ ] **Step 1: Write the failing tests** in `tests/test_sampler_ui.py` (the `main_window` fixture pattern from `tests/test_engine_options.py`; a fake sound service or the real one with `process_factory` fakes; the library is built with the `mini_library` builder helpers)

```python
def test_sampler_mode_and_sample_bits_are_selectable(main_window)
def test_sample_bits_change_applies(main_window)              # combo -> settings.sample_bits == 24
def test_voice_menu_has_sample_item_only_in_sampler_mode(main_window)  # _voice_menu_actions texts
def test_sample_voice_dialog_lists_library_voices_and_filters(main_window, tmp_path)
def test_sample_voice_dialog_sets_the_ref(main_window, tmp_path)       # select item, volume -3, cents 4 -> voice.sample == SampleVoiceRef(id, path, -3.0, 4.0)
def test_choosing_none_clears_the_ref(main_window, tmp_path)
def test_missing_current_voice_is_listed_as_missing(main_window, tmp_path)
def test_silent_voice_is_marked_in_registers(main_window):
    # sampler mode; service silence {1: "missing-voice"} + sampler_status_changed -> QLabel#voice-silent text "Silent", tooltip from the table; synth mode -> no marker
def test_load_dialog_opens_after_300_ms_and_closes_on_ok(main_window)  # progress then finished within 300 ms -> never shown
def test_load_dialog_shows_refusal_and_stop_sends_cancel(main_window)
def test_engine_samples_label_shows_lock_warning(main_window)
def test_preferences_close_resyncs_the_sampler_config(main_window, monkeypatch)
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/test_sampler_ui.py -v`
Expected: FAIL.

- [ ] **Step 3: Implement** the dialogs, the panel changes, the window wiring and the QSS.

- [ ] **Step 4: Run the full suite**

Run: `python -m pytest -q`
Expected: only the three known failures. `tests/test_dialogs.py` (no `QMessageBox`/`QInputDialog`) passes.

- [ ] **Step 5: Commit**

```bash
git add organizer tests
git commit -m "feat(ui): sampler voice menu and dialog, load progress, silent voice markers, sample memory option"
```

---

### Task 11: End-to-end on the real engine, import tool, optional real-set test, docs

**Model:** implementer Sonnet 5.5; reviewer Opus 5.5. The reviewer checks that the end-to-end test really goes through the real loader and Rust engine, and that the docs match the names.

**Files:**
- Create: `tests/sound/test_sampler_end_to_end.py`, `tests/sound/test_sampler_real_sets.py`, `tools/sampler_import.py`
- Modify: `CLAUDE.md`, `README.md`, `sound/README.md`

**Interfaces:**
- `python -m tools.sampler_import --definition NAME [--root PATH] [--perspective P] [--stops "Montre 8,Bourdon 16,..."] [--library PATH]`. The root defaults to `ORGANIZER_HAUPTWERK_ROOT` or `D:\Program Files\Hauptwerk\Samplesets\HauptwerkSampleSetsAndComponents`, and the library to `UiSettings().library_directory`. It runs plan 3's `scan_installation`, `build_preview` and `run_import`, selecting only the named stops (matched on `VoicePreview.name`, case-insensitive) or every selected stop. It prints the folder, voice names and ids, and GB copied. It never writes under the root (plan 3 guarantees read-only sources).

- [ ] **Step 1: Write the end-to-end test** `tests/sound/test_sampler_end_to_end.py` (`native` fixture skips without a build; `mini_library`; real `SampleLoader`, `SoundEngineCore`, `NativeMixer`, `organ_engine.Engine`; no audio device; audio pulled with `engine.render`)

```python
def test_sampled_voice_plays_at_the_recorded_pitch_and_releases(native, mini_library):
    # FullSync(mode "sampler", voice Principal 8 ref, keyboard with it, drawn) + SamplerConfig(library, 16, 95); flush_pending;
    # wait for SamplerStatus without "loading"; NoteEvent on 57 (A3, 220 Hz in the mini set at A=440):
    # rfft peak of 1 s of L at 220 Hz ± 1 Hz; note off -> output below 1e-4 within release length + 30 ms + 2 blocks; stats().active == 0
def test_tuning_change_shifts_pitch_without_reloading(native, mini_library):  # TuningChanged(415, "equal") -> peak at 220*415/440; source_bytes unchanged
def test_24_bit_reload_and_mode_switch_free_memory(native, mini_library):
    # bits 24 -> source_bytes ≈ 1.5x; FullSync synth -> source_bytes == 0 after flush
def test_abort_on_limit_frees_memory(native, mini_library):  # probe whose available() collapses after 1 file -> source_bytes back to the pre-job value
```

`tests/sound/test_sampler_real_sets.py`: `pytestmark = [pytest.mark.slow, pytest.mark.skipif(not ROOT.exists(), ...)]`, plus the `native` fixture.

```python
def test_polyphony_512_imports_loads_and_sounds(native, tmp_path):
    # plan 3 run_import of "PolyphonyTestingOrgan-For512MBMemory" into tmp_path; load both voices through SampleLoader;
    # one note: non-silent output, no NaN, active == number of layers on that key
```

- [ ] **Step 2: Run them**

Run: `python tools/build_engine.py; python -m pytest tests/sound/test_sampler_end_to_end.py tests/sound/test_sampler_real_sets.py -v -rs`
Expected: PASS (the real-set test passes on the user's machine, or is SKIPPED elsewhere).

- [ ] **Step 3: Write the tool and the docs.** `CLAUDE.md`, `sound/` section: `sample_pitch.py` (rate and gain rules, `SAMPLER_GAIN_DB`), `samples.py` (`SampleSpec` = bank key, `SourceRef`), `sampler_voice.py`, `sample_loader.py` (jobs = full desired set, free first, estimate, abort, supersede, lock warning), the protocol additions, the idle pump, the Rust `sample*.rs` modules (packed 24 bit, cubic, baked loop crossfade, aligned release, VirtualAlloc/VirtualLock with working-set growth). `organizer/` section: `SampleVoiceRef` and profile version 4; `voice_silence`, `sync_sampler_config`, `cancel_load`; the voice menu hook `_voice_menu_actions`; `SampleLoadDialog`/`SampleVoiceDialog`. Commands: `python -m tools.sampler_import`. `README.md`: Sampler mode, choosing library voices, the RAM limit and locking, 16/24 bit. `sound/README.md`: the new modules.

- [ ] **Step 4: Run the full suite and the crate tests**

Run: `python -m pytest -q; cargo test --release --manifest-path native/organ_engine/Cargo.toml`
Expected: only the three known pytest failures; cargo passes.

- [ ] **Step 5: Commit**

```bash
git add tests/sound tools CLAUDE.md README.md sound/README.md
git commit -m "test(sound): sampler end to end on the Rust engine; import tool; docs"
```

---

### Task 12 (optional): Listening verification with the user's installed sets

**Model:** the controller session itself, with the user. Listening needs the user, and subagents cannot ask.

**Files:** none, unless the user agrees to change a constant. Allowed changes: `SAMPLER_GAIN_DB`, `RELEASE_XFADE_DEFAULT_MS`, `RELEASE_XFADE_MIN_MS`/`MAX_MS`, `LOOP_XFADE_MAX_MS` and `INTERPOLATION`. Each gets its own commit, and the test whose numbers depend on it is updated in that commit.

- [ ] **Step 1: Import a few voices (read-only source).** Ask the user which set to start with (Szczecinek or Lipiny are the smallest real ones). Then run, for example: `python -m tools.sampler_import --definition "Szczecinek" --stops "Principal 8,Bourdon 16,Octave 4,Mixtur,Trompete 8,Vox coelestis 8,Subbass 16"`. If a name does not match, the tool lists the available names. Also offer St. Maximin Extended (original meantone) for the temperament check.
- [ ] **Step 2: Build a test profile in the app.** Create a profile with a manual and a pedal keyboard on the user's MIDI keyboard, set Engine > Simulation to "Sampler", add a voice per imported stop, and pick each one with right-click > Sample voice...
- [ ] **Step 3: Go through the checklist with the user** and write each answer (OK / problem plus a description) into the task report:
  1. Load: the progress dialog appears, "Stop loading" stops it and the voices show "Silent" ("Not loaded"). "Load samples" loads again. The Engine tab shows the GB figure, which roughly matches Task Manager for the engine process, and says "locked" (or shows the warning).
  2. RAM limit: in Preferences set 10 %, then press Load samples. The refusal message appears with GB numbers and nothing crashes. Set the limit back.
  3. Attack: low C and high C of Principal 8 sound natural, with no click at the onset.
  4. Sustain: hold low C of Principal 8 and Bourdon 16 for 20 s. Listen for a click or a periodic thump at the loop point.
  5. Release: short notes (0.2 s) and long notes (5 s) on Principal and Trompete. The tail sounds natural, with no click, no dip (a short "hole") and no doubled attack at key up.
  6. Fast repetition and trills: overlapping releases, no machine-gun clicks.
  7. Tutti: all voices drawn and a full chord held, then released at once. No crackle or dropout (also try buffer 256).
  8. Celeste: Vox coelestis with Principal 8 still beats as in the original.
  9. Mixture: both ranks of the mixture sound, with no missing keys.
  10. Tuning: A4 440 versus the set's own pitch (Szczecinek about 442 Hz, Task 7 of plan 3). With a tuner app on A4 Principal 8: 440 ± 1 cent. Temperament Werckmeister III versus Equal: thirds audibly change.
  11. St. Maximin "Original": temperament "Original (from samples)" sounds in its meantone at A = 390 Hz shifted to the profile's A4. Equal makes it equal.
  12. 16 bit versus 24 bit: switch it, the voices reload, and say whether any difference is audible in quiet release tails.
  13. Volume and cents per voice: -6 dB and +20 cents act at once on a held note.
  14. Swell and tremolo (plan 2) act on sampled voices.
  15. Overall level compared with Hauptwerk at the same master volume. Should `SAMPLER_GAIN_DB` change?
- [ ] **Step 4: Act on the answers.** Change only the constants listed under Files, and only with the user's agreement. Any problem outside them (for example a dip despite alignment) is described in the report for a follow-up plan, with the voice, the key and how to reproduce it.

---

## Execution models

- **Controller session:** Opus 5.5. It dispatches, reads reports and reviews, and runs Task 12 with the user.
- **Per task:** see each task's **Model:** line (implementer; reviewer). Fable 5.2 implements the DSP (Task 2) and reviews the loader (Task 6), the two places where an error is audible or leaks memory without failing a test.
- **Final whole-branch review:** Fable 5.2. Look specifically for: any allocation, lock, file access or `Arc` drop reachable from `render`/`release` in `sample.rs`; reads past the 24-bit buffer; every exit path of `SampleLoader` (cancel, supersede, abort, error, stop) freeing exactly the sources that attempt added; the bank never freeing a spec a running voice still uses; `SourceRef` sources surviving `_install_mixer`; profile version 4 refusing nothing older; and the app process still never importing numpy or `organ_engine`.
- **Fallback when Fable 5.2 is unavailable:** Opus 5.5 implements Task 2 (then reviewed by a second, independent Opus 5.5 with a fresh context) and reviews Task 6 and the whole branch.

---

## Interfaces for later plans

- **Profile reference (plan 5):** "Create from samples" sets `Voice.sample = SampleVoiceRef(report_voice.voice_id, report_voice.rel_path)` for each imported voice, in addition to name, type, footage and Anches, and sets `engine_mode = "sampler"` with `OrganService.set_engine_mode`. Plan 5 warns before deleting a library voice that profiles use: scan profiles for `voices[*].sample.voice_id`. The Preferences library folder is `UiSettings.library_path` / `library_directory` (it already exists, so plan 3's suggested `library_root` key is not needed).
- **Engine (plan 6):** generated layers (`LayerData.generated = True`) need nothing new. `plan_voice` treats them as ordinary layers, and a regenerated file has a new path or range, so the next job reloads it.
- **Voice menu (plan 7):** extend `VoicesPanel._voice_menu_actions(voice)` with the synth items ("Parameters...") when `engine_mode == "synth"`.
- **Engine API:** `Engine.add_sample(spec: dict) -> (id, bytes, locked, code)`, `organ_engine.locked_bytes()`, `SAMPLE_STORAGE_BITS`. `VoiceState.pos2` exists for any source that needs a second head.
- **Protocol additions:** `VoiceSample` (on `VoiceAdded`/`VoiceChanged`), `SamplerConfig`, `LoadCancel`, `LoadProgress`, `LoadFinished`, `SamplerStatus`.
- **Tunable by ear (plan 7b or later):** `sound/sample_pitch.SAMPLER_GAIN_DB`; Rust `RELEASE_XFADE_*`, `SAMPLE_ATTACK_MS`, `NO_RELEASE_FADE_MS`, `INTERPOLATION`; Python `LOOP_XFADE_MAX_MS`.
