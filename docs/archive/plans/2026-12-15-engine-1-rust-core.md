# Organ Engine Plan 1: Rust Core Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the numba mixer with a multithreaded stereo Rust core (PyO3 + maturin). It sounds the same as today, adds a soft limiter, polyphony stealing and several instances per pipe, reopens the audio stream inside the engine process, and lets the built-in engine work without the Hauptwerk loopMIDI ports.

**Architecture:** The engine process keeps its Python shape: the `sounddevice` stream, `SoundEngineCore`, which decides what sounds, and the pipe wavetables built with numpy. The mixer and kernel move to a Rust crate `native/organ_engine` that is exposed as the Python module `organ_engine`. Control calls from non-audio threads push commands into a lock-free SPSC ring. The audio callback makes one call, `Engine.render(outdata)`. That call releases the GIL, drains the ring, renders the voices on a fixed worker pool into per-keyboard stereo buses, and runs master gain, the limiter and the output write. Sources (wavetables now; samples and multi-table synth pipes later) are immutable `Arc<dyn Source>` objects. They are built off the audio thread and returned to the control side through a garbage ring, so the audio thread never frees them.

**Tech Stack:** Rust (stable, MSVC host), PyO3 (abi3-py311), maturin, `rtrb` (SPSC rings), `windows-sys` (MMCSS); Python 3.11+, numpy, sounddevice, PySide6, pytest.

**Spec:** `docs/superpowers/specs/2026-12-15-organ-engine-design.md` (Polish). This plan implements row 1 of section 12 ("Jądro w Ruście").

## Global Constraints

- Python 3.11+; Windows 10 is the target platform. `midi/` and `sound/` stay Qt-free, and `sound/` never imports `organizer` or `midi` (spec 11).
- Rust with PyO3 + maturin. The `sounddevice` stream stays in Python, in the engine process. The callback calls Rust, which releases the GIL and runs the work in parallel (spec 2).
- Stereo on the whole path (spec 3).
- No allocation, no deallocation and no blocking lock in the Rust render path (spec 11: "callback audio bez alokacji i blokad").
- A change of device, driver or buffer, including the exclusive-to-shared fallback, reopens the stream in the same process. Sources are not rebuilt (spec 3).
- Polyphony: beyond the limit the oldest is cut, releasing ones first, with a short fade. One polyphony unit = one sounding pipe (layer) (spec 3).
- The same pipe may sound as several instances at once: a re-press during the release starts a new one (spec 3).
- Master volume (global), a soft limiter on the output and a limiter lamp (spec 3).
- Working without Hauptwerk: when the engine is enabled, missing loopMIDI ports must not block registers, Generals or Crescendo. When the host port works, MIDI behaviour is unchanged (spec 3).
- Remove numba, including `tests/sound`, `configure_numba_cache` and `test_sound_entry` (spec 11).
- Without a built Rust module the app starts and the engine reports an error. Engine tests skip cleanly (spec 11).
- Performance target: 2000 stereo pipes with interpolation at buffer 512 / 48 kHz on 8 cores without dropouts (spec 11). The default polyphony limit (256 today) rises after the plan 1 measurement (spec 3).
- Tests need no audio hardware and no loopMIDI. `tests/conftest.py` keeps `ORGANIZER_DISABLE_SOUND=1`, and no test spawns the real engine unless a factory is injected.
- Out of scope: PyInstaller and any packaging (plan 8), sampler, synth models, swell, tremolo, tuning, engine mode switch.
- Known failures on the base commit, not caused by and not to be fixed by this plan: `tests/test_engine_benchmark.py::test_no_loss_at_1000_msgs_per_second_mixed`, `tests/test_engine_benchmark.py::test_keyboard_path_p99_under_2ms` (MIDI timing) and `tests/test_theme_integration.py::test_full_window_builds_with_stylesheet_applied` (expects 9 tabs). Every task's gate is "no failures except these three". This plan adds no tab.

## Review Focus

1. Fast repeated notes (trills, a re-press while a key is still releasing) on many drawn voices. Each press must start a new instance while the older ones finish their release, with no click, and the active count must stay bounded by the polyphony limit. Pinned by Task 2 `repress_during_release_keeps_both_instances`, Task 3 `repress_during_release_sounds_two_instances` and Task 6 `test_repress_during_release_starts_a_new_handle`.
2. A full tutti while the polyphony limit is low (for example 64). The newest notes must always sound. Releasing instances are cut first, then the oldest sounding ones, and each is faded out without a click. Pinned by Task 2 `steals_oldest_releasing_then_oldest_sounding` and Task 3 `steal_fade_has_no_click`.
3. The device is unplugged, or the reopened stream fails in shared mode. The engine process stays alive, the Engine tab shows the error, and the next device change recovers without a restart and without a new FullSync. Pinned by Task 7 `test_reopen_failure_keeps_process_alive_and_recovers` and Task 8 `test_shared_stream_failure_is_an_error_but_keeps_the_session`.
4. The loopMIDI ports are missing while the engine is enabled. Registers with "Receive host confirmation", Generals and Crescendo apply model-only, with no `midi_error` flood. With the engine disabled, today's errors stay. Pinned by Task 9 `test_host_confirmed_voice_applies_model_only_when_host_down_and_engine_on` and `test_host_down_and_engine_off_keeps_todays_error`.
5. A fresh clone with no module built, or a build older than the Rust sources. The app starts and the Engine tab names the build command. Tests skip when the module is missing and fail loudly when the build is stale. Pinned by Task 1 `test_missing_module_error_names_the_build_command`, `test_installed_build_matches_sources` and Task 7 `test_missing_native_module_sends_failed`.

---

## File Structure

New Rust crate `native/organ_engine/` (Python module `organ_engine`):

| File | Responsibility |
|---|---|
| `Cargo.toml`, `Cargo.lock` (committed), `pyproject.toml`, `build.rs` | crate, maturin config, source-hash embedding |
| `src/lib.rs` | module tree, constants, `#[pymodule]` only under feature `python` |
| `src/source.rs` | `Source` trait, `VoiceState`, `StartParams`, `BlockCtx`, `ReleaseMode`, `SourceId` |
| `src/table.rs` | `TableSource` (single-cycle wavetable, linear interpolation) |
| `src/voices.rs` | `SlotPool`: slots, dense active list, age lists, stealing |
| `src/handles.rs` | `HandleMap`: fixed open-addressing `u64 handle -> slot` |
| `src/command.rs` | `Command` enum, `Controller` (control side: producer, backlog, garbage, ids) |
| `src/engine.rs` | `Engine`, `EngineConfig`, `Renderer` (audio side), `AudioCell` |
| `src/bus.rs` | `Bus`, `BusParam` (per-keyboard bus, plan 2 modulation hook) |
| `src/limiter.rs` | `Limiter` (stereo-linked soft peak limiter) |
| `src/pool.rs` | `WorkerPool` (fixed render threads, spin-then-park, MMCSS) |
| `src/denormal.rs` | FTZ/DAZ guard |
| `src/stats.rs` | `SharedStats` atomics, `StatsSnapshot` |
| `src/py.rs` | PyO3 bindings (`Engine`, `EngineStats`) |
| `tests/no_alloc.rs`, `tests/render.rs`, `tests/parallel.rs` | integration tests (counting allocator in `no_alloc.rs`) |

Python:

| File | Change |
|---|---|
| `tools/build_engine.py` | Create: build the wheel with maturin and install it into `native/organ_engine/build/site`; `--check` |
| `sound/native.py` | Create: loader (`load_native`, `create_engine`, `source_hash`, `NativeEngineUnavailable`) |
| `sound/sources.py` | Create: `Layer`, `TableData` (pipe -> engine source description) |
| `sound/native_mixer.py` | Create: `NativeMixer` (the core's mixer, backed by `organ_engine.Engine`), `DEFAULT_GAIN` |
| `sound/pipes.py` | Modify: `VirtualPipe.layers()` |
| `sound/core.py` | Modify: drop `process`, close replaced mixers, FullSync replaces the mixer |
| `sound/process.py` | Rewrite: control thread, engine factory, stereo render callback, in-process reopen |
| `sound/protocol.py` | Modify: `AudioConfigChanged`, `StreamStatus`, `Stats.limiter_active` |
| `sound/entry.py` | Modify: pass `engine_factory` through |
| `sound/settings.py` | Modify: default `max_polyphony` after measurement (Task 10) |
| `sound/mixer.py`, `sound/kernel.py`, `tests/sound/test_mixer.py`, `tests/sound/test_kernel.py` | Delete |
| `organizer/services/sound_service.py` | Modify: in-process reopen and fallback, `_ready`, `limiter_changed`, `plays_locally` |
| `organizer/ui/panels/engine_panel.py`, `organizer/styles/main.qss` | Modify: limiter lamp |
| `organizer/services/midi_components/engine_adapter.py`, `organizer/services/midi_service.py`, `midi/communication_driver.py`, `organizer/ui/panels/generals_panel.py`, `organizer/ui/panels/profiles_panel.py`, `organizer/ui/main_window.py` | Modify: work without the host port |
| `tools/engine_dropout_check.py` | Create: real-device underrun measurement |
| `requirements.txt`, `.gitignore`, `CLAUDE.md`, `README.md`, `sound/README.md`, `midi/README.md` | Modify |

---

### Task 0: Toolchain prerequisites (controller does this itself, with the user)

**Model:** the controller session itself (no subagent). The user has to consent to the installs, and subagents cannot ask.

**Files:** none (no commit).

- [ ] **Step 1: Check what is present**

Run (PowerShell):
```powershell
rustc --version; cargo --version
& "C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe" -all -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
& "C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe" -all -products * -requiresAny -requires Microsoft.VisualStudio.Component.Windows10SDK.* Microsoft.VisualStudio.Component.Windows11SDK.* -property installationPath
python --version; python -m maturin --version
```
Expected today: rustc, cargo and maturin are not found. The vswhere lines show whether the MSVC C++ x64 tools and a Windows SDK exist. The `Visual Studio\2019` folder may lack them.

- [ ] **Step 2: Ask the user before installing anything**

Ask in chat and wait for a clear yes for each item that is missing:
1. Rust via rustup: `winget install --id Rustlang.Rustup -e`. If winget is unavailable, the user downloads `rustup-init.exe` from https://rustup.rs themselves.
2. Only if Step 1 found no MSVC x64 tools or no SDK: Visual Studio 2022 Build Tools with the C++ workload: `winget install --id Microsoft.VisualStudio.2022.BuildTools -e --override "--wait --passive --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended"` (about 2-6 GB).
3. maturin into the user's Python: `python -m pip install --user "maturin>=1.7,<2"`.

Do not continue past this step without the answers.

- [ ] **Step 3: Configure and verify the Rust toolchain** (new shell, so PATH picks up `%USERPROFILE%\.cargo\bin`)

Run: `rustup default stable-x86_64-pc-windows-msvc; rustc -vV`
Expected: `host: x86_64-pc-windows-msvc`; release 1.80 or newer.

- [ ] **Step 4: Prove the linker works**

Run: `cargo new --lib <scratchpad>\smoke; cargo build --release --manifest-path <scratchpad>\smoke\Cargo.toml`
Expected: `Finished release`. A `link.exe not found` error means item 2 of Step 2 is still needed.

- [ ] **Step 5: Verify maturin**

Run: `python -m maturin --version`. Expected: `maturin 1.x`.

- [ ] **Step 6: Record the test baseline**

Run: `python -m pytest -q -p no:cacheprovider`
Expected: only the three known failures listed in Global Constraints. Keep the output, because task reviewers compare against it.

---

### Task 1: Crate skeleton, build tool and loader

**Model:** implementer Sonnet 5.5; reviewer Sonnet 5.5. The work is build plumbing with exact specifications and low algorithmic risk.

**Files:**
- Create: `native/organ_engine/Cargo.toml`, `native/organ_engine/pyproject.toml`, `native/organ_engine/build.rs`, `native/organ_engine/src/lib.rs`, `native/organ_engine/src/py.rs`
- Create: `tools/build_engine.py`, `sound/native.py`
- Modify: `.gitignore` (add `native/organ_engine/target/`; `build/` is already ignored), `requirements.txt` (add `maturin>=1.7,<2`)
- Test: `tests/sound/test_native_loader.py`, `tests/sound/conftest.py` (add fixture `native`)

**Interfaces:**
- Produces (Rust): crate `organ_engine`, `[lib] crate-type = ["cdylib", "rlib"]`, feature `python = ["dep:pyo3"]` (pyo3 with `abi3-py311`). maturin builds with `features = ["python", "pyo3/extension-module"]`, so plain `cargo test` needs no Python. Module constants: `API_VERSION: int = 1`, `SOURCE_HASH: str` (16 lowercase hex digits).
- Produces (Python, `sound/native.py`): `REQUIRED_API_VERSION = 1`, `NATIVE_DIR: Path` (`<repo>/native/organ_engine`), `NATIVE_SITE: Path` (`NATIVE_DIR / "build" / "site"`), `BUILD_COMMAND = "python tools/build_engine.py"`, `class NativeEngineUnavailable(RuntimeError)`, `load_native() -> ModuleType`, `create_engine(sample_rate: int, max_polyphony: int) -> Any` (Task 5 fills its body), `source_hash(root: Path = NATIVE_DIR) -> str`.
- Produces (tests): the fixture `native` in `tests/sound/conftest.py` returns `load_native()` or calls `pytest.skip(str(exc))` on `NativeEngineUnavailable`.

Decisions this task pins:
- The build does not install into the system site-packages and needs no venv. `tools/build_engine.py` runs `python -m maturin build --release --manifest-path native/organ_engine/Cargo.toml --interpreter <sys.executable> --out <tempdir>`. It then deletes `NATIVE_SITE` and runs `python -m pip install --no-deps --target <NATIVE_SITE> <wheel>`. `load_native()` inserts `str(NATIVE_SITE)` at `sys.path[0]` once if that folder exists, then imports `organ_engine`. If the folder is absent, the plain import still works for anyone who used `maturin develop` in a venv. As a result each worktree has its own build, and the spawned engine child finds the module because it imports `sound.native`.
- `source_hash`: FNV-1a 64 (offset `0xcbf29ce484222325`, prime `0x100000001b3`) over `Cargo.toml`, `build.rs` and every `src/**/*.rs`. Files are sorted by their `/`-joined path relative to the crate root. Each file feeds `path bytes, 0x00, raw content bytes, 0x00`. The result is formatted as `f"{h:016x}"`. `build.rs` computes the same hash, emits `cargo:rustc-env=ORGAN_ENGINE_SOURCE_HASH=<hex>` and `cargo:rerun-if-changed` for `src`, `Cargo.toml` and `build.rs`.
- `load_native()` raises `NativeEngineUnavailable` in two cases: on `ImportError`, with a message that contains `BUILD_COMMAND`; and when `module.API_VERSION != REQUIRED_API_VERSION`, with a message containing "rebuild" and `BUILD_COMMAND`. A stale `SOURCE_HASH` is not a runtime error. Only tests and `--check` enforce it.
- If deleting `NATIVE_SITE` fails with `PermissionError` (the `.pyd` is loaded by a running ORGANizer), the tool exits 2 and prints "Close ORGANizer (the sound engine module is in use) and run again."

- [ ] **Step 1: Write the failing tests** in `tests/sound/test_native_loader.py`

```python
def test_source_hash_is_stable_and_order_independent(tmp_path):
    # crate-like tree: Cargo.toml, build.rs, src/a.rs, src/sub/b.rs
    ...
    first = source_hash(tmp_path)
    assert first == source_hash(tmp_path)
    assert len(first) == 16 and int(first, 16) >= 0
    (tmp_path / "src" / "a.rs").write_bytes(b"changed")
    assert source_hash(tmp_path) != first

def test_source_hash_ignores_files_outside_the_inputs(tmp_path):
    # adding target/x.rs or README.md does not change the hash

def test_missing_module_error_names_the_build_command(monkeypatch, tmp_path):
    monkeypatch.setattr(native, "NATIVE_SITE", tmp_path / "absent")
    monkeypatch.setitem(sys.modules, "organ_engine", None)  # import fails
    with pytest.raises(NativeEngineUnavailable, match="tools/build_engine.py"):
        native.load_native()

def test_api_version_mismatch_asks_for_a_rebuild(monkeypatch):
    monkeypatch.setitem(sys.modules, "organ_engine", SimpleNamespace(API_VERSION=999, SOURCE_HASH="0"))
    with pytest.raises(NativeEngineUnavailable, match="rebuild"):
        native.load_native()

def test_build_check_reports_missing_build(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(native, "NATIVE_SITE", tmp_path / "absent")
    monkeypatch.setitem(sys.modules, "organ_engine", None)
    assert build_engine.main(["--check"]) == 1
    assert "not built" in capsys.readouterr().out

def test_installed_build_matches_sources(native):   # skipped without a build
    assert native.API_VERSION == REQUIRED_API_VERSION
    assert native.SOURCE_HASH == source_hash(), "stale build: run python tools/build_engine.py"
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/sound/test_native_loader.py -v`
Expected: FAIL with `ModuleNotFoundError: sound.native`.

- [ ] **Step 3: Implement** `sound/native.py`, `tools/build_engine.py` (`main(argv: list[str] | None = None) -> int`; flags `--check` and `--debug`, where `--debug` drops `--release`), the crate files and an empty `#[pymodule] fn organ_engine` that exports `API_VERSION` and `SOURCE_HASH` (`env!("ORGAN_ENGINE_SOURCE_HASH")`). `Cargo.toml`: `edition = "2021"`, `rust-version = "1.80"`, `[profile.release] lto = "thin", codegen-units = 1, debug = 1`; dependency versions are the newest compatible ones, locked by the committed `Cargo.lock`.

- [ ] **Step 4: Build and run the tests**

Run: `python tools/build_engine.py; python tools/build_engine.py --check; python -m pytest tests/sound/test_native_loader.py -v; cargo test --manifest-path native/organ_engine/Cargo.toml`
Expected: the build succeeds and `--check` prints `organ_engine up to date (<hash>)` and exits 0. All six tests pass (the last one is not skipped). `cargo test` passes with 0 tests.

- [ ] **Step 5: Commit**

```bash
git add native/organ_engine tools/build_engine.py sound/native.py tests/sound/test_native_loader.py tests/sound/conftest.py .gitignore requirements.txt
git commit -m "feat(engine): Rust crate skeleton, build tool and native loader"
```

---

### Task 2: Source trait, wavetable source, slot pool and handle map

**Model:** implementer Opus 5.5; reviewer Opus 5.5. These are the data structures and stealing semantics that everything else builds on. They are pure Rust and single-threaded.

**Files:**
- Create: `native/organ_engine/src/source.rs`, `src/table.rs`, `src/voices.rs`, `src/handles.rs` (unit tests inside each, `#[cfg(test)]`)
- Modify: `native/organ_engine/src/lib.rs` (modules, constants)

**Interfaces:**
- Produces (constants in `lib.rs`): `MAX_POLYPHONY: u32 = 16384`, `SLOT_CAPACITY: usize = 32768`, `HANDLE_MAP_CAPACITY: usize = 65536`, `MAX_SOURCES: usize = 262_144`, `MAX_BUSES: usize = 8`, `BLOCK: usize = 1024`, `STEAL_FADE_MS: f32 = 8.0`.
- Produces (`source.rs`), the extension point for plans 4 and 7:

```rust
#[derive(Clone, Copy, PartialEq, Eq, Hash, Debug)] pub struct SourceId(pub u32);
pub struct StartParams { pub rate: f64, pub gain: f32, pub pan: f32 }
/// Per-instance state owned by the slot; plain data, no heap.
pub struct VoiceState { pub pos: f64, pub rate: f64, pub aux: [f32; 8], pub aux_i: [u32; 4], pub released: bool }
pub struct BlockCtx<'a> { pub sample_rate: f32, pub frames: usize, pub pitch: Option<&'a [f32]> }
pub enum ReleaseMode { Ramp { ms: f32 }, Source }
pub trait Source: Send + Sync + 'static {
    fn start(&self, v: &mut VoiceState, p: &StartParams, random: f64);
    /// Overwrite l[..n], r[..n] with dry stereo (before envelope, gain, pan,
    /// bus). Return n; n < ctx.frames means the instance has ended after n frames.
    fn render(&self, v: &mut VoiceState, ctx: &BlockCtx, l: &mut [f32], r: &mut [f32]) -> usize;
    fn release_mode(&self) -> ReleaseMode;
    /// Key up, called only when release_mode() is Source.
    fn release(&self, _v: &mut VoiceState) {}
    fn attack_ms(&self) -> f32 { 0.0 }
    fn bytes(&self) -> usize;
}
```

- Produces (`table.rs`): `TableSource::new(data: Box<[f32]>, attack_ms: f32, release_ms: f32) -> Result<TableSource, &'static str>`. The length must be a power of two and at least 2. `start` sets `pos = random` (phase in cycles, range [0, 1)) and `rate = p.rate` (cycles per output frame). `render` uses linear interpolation `a + (b - a) * frac` with index wrap by mask; this matches today's `kernel.render`. When `ctx.pitch` is `Some`, the per-frame step is `rate * pitch[i]`. It writes the same value to `l` and `r`. `release_mode()` returns `Ramp { ms: release_ms }`.
- Produces (`voices.rs`):

```rust
#[derive(Clone, Copy, PartialEq, Eq, Debug)] pub enum SlotState { Free, Sounding, Releasing, Stolen }
pub struct Slot { pub state: SlotState, pub source: SourceId, pub bus: u8, pub handle: u64,
                  pub env: f32, pub gain_l: f32, pub gain_r: f32, pub voice: VoiceState, /* list links */ }
pub struct SlotPool { /* SLOT_CAPACITY slots, dense active list, three intrusive FIFO lists */ }
impl SlotPool {
    pub fn new() -> SlotPool;                       // allocates everything once
    pub fn set_limit(&mut self, max: u32);
    pub fn active(&self) -> u32;                     // Sounding + Releasing (Stolen excluded)
    /// Make room for one start (steal while active() >= limit), then take a slot.
    pub fn acquire(&mut self, on_steal: impl FnMut(&mut Slot)) -> usize;
    pub fn release(&mut self, slot: usize);          // Sounding -> Releasing (tail of releasing list)
    pub fn steal(&mut self, slot: usize);            // any -> Stolen (counted out of active())
    pub fn free(&mut self, slot: usize);             // -> Free, removed from lists and dense list
    pub fn active_slots(&self) -> &[u32];            // dense list of every non-Free slot
    pub fn slot(&self, i: usize) -> &Slot; pub fn slot_mut(&mut self, i: usize) -> &mut Slot;
}
```
Stealing order: first the oldest releasing slot, ordered by release time; then the oldest sounding slot, ordered by start time. When all `SLOT_CAPACITY` slots are taken, `acquire` reuses the oldest Stolen slot, which is almost silent by then. Every operation is O(1), with no heap and no scan.
- Produces (`handles.rs`): `HandleMap::new()` (capacity `HANDLE_MAP_CAPACITY`, linear probing, backward-shift deletion, key 0 reserved as empty), `insert(handle: u64, slot: u32)`, `get(handle) -> Option<u32>`, `remove(handle) -> Option<u32>`.

- [ ] **Step 1: Write the failing unit tests**

```rust
// table.rs
#[test] fn rejects_non_power_of_two() { assert!(TableSource::new(vec![0.0; 3].into(), 8.0, 60.0).is_err()); }
#[test] fn linear_interpolation_matches_python_kernel() {
    // table [0, 1, 0, -1] repeated to 4, rate 0.125 cycles/frame, pos 0 -> l = [0, .5, 1, .5, 0, -.5, -1, -.5]; r == l
}
#[test] fn pitch_buffer_scales_the_step() { /* pitch = [2.0; 4] with rate 0.125 -> l = [0, 1, 0, -1] */ }
// voices.rs
#[test] fn steals_oldest_releasing_then_oldest_sounding() {
    // limit 3: acquire a,b,c (sounding); release(b); acquire d -> b stolen;
    // acquire e -> a stolen (oldest sounding); active() == 3 after each acquire
}
#[test] fn releasing_order_is_by_release_time() { /* release c then a; next steal takes c */ }
#[test] fn repress_during_release_keeps_both_instances() {
    // a sounding -> release(a); acquire a2: a stays Releasing, both in active_slots(), active() == 2
}
#[test] fn stolen_slots_do_not_count_and_full_pool_reuses_oldest_stolen() { /* limit 16384, fill SLOT_CAPACITY */ }
#[test] fn lowering_limit_then_acquire_steals_down_to_limit() { /* 10 sounding, set_limit(4), acquire -> active() == 4 */ }
// handles.rs
#[test] fn insert_get_remove_with_collisions_and_wraparound() { /* handles h, h + CAP, h + 2*CAP; remove middle; others still found */ }
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `cargo test --manifest-path native/organ_engine/Cargo.toml`
Expected: compile errors (types not defined).

- [ ] **Step 3: Implement the four modules** with the signatures above. The intrusive lists are three `prev`/`next: u32` link pairs per slot plus head/tail per list (sounding, releasing, stolen). The dense list uses swap-remove, with each slot's index into it stored on the slot.

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `cargo test --manifest-path native/organ_engine/Cargo.toml`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add native/organ_engine
git commit -m "feat(engine): source trait, wavetable source, slot pool with stealing, handle map"
```

---

### Task 3: Single-threaded engine: commands, sources, envelopes, buses, limiter, denormals

**Model:** implementer Fable 5.2; reviewer Opus 5.5. This is the real-time contract: lock-free command and garbage rings, source retirement, no allocation, `unsafe` audio cell. A mistake here shows up as clicks or crashes that later tasks cannot see.

**Files:**
- Create: `native/organ_engine/src/command.rs`, `src/engine.rs`, `src/bus.rs`, `src/limiter.rs`, `src/denormal.rs`, `src/stats.rs`
- Test: `native/organ_engine/tests/render.rs`, `native/organ_engine/tests/no_alloc.rs`

**Interfaces:**
- Consumes: Task 2 (`Source`, `TableSource`, `SlotPool`, `HandleMap`, constants).
- Produces (`engine.rs`, the pure-Rust API that Task 5 wraps one to one):

```rust
pub struct EngineConfig { pub sample_rate: u32, pub max_polyphony: u32, pub threads: usize /*0 = auto*/, pub seed: u64 }
#[derive(Debug)] pub enum EngineError { TooManySources }
pub struct Engine { /* control: Mutex<Controller>, audio: AudioCell<Renderer>, stats: Arc<SharedStats> */ }
impl Engine {
    pub fn new(cfg: EngineConfig) -> Engine;
    // control side: any non-audio thread; serialised by the control mutex
    pub fn add_source(&self, src: Arc<dyn Source>) -> Result<SourceId, EngineError>;
    pub fn remove_source(&self, id: SourceId);
    pub fn start(&self, handle: u64, source: SourceId, bus: u8, params: StartParams);
    pub fn release(&self, handle: u64);
    pub fn release_all(&self);
    pub fn set_master(&self, value: f32);           // clamped 0..=1
    pub fn set_max_polyphony(&self, n: u32);        // clamped 1..=MAX_POLYPHONY
    pub fn set_sample_rate(&self, rate: u32);
    pub fn set_bus_param(&self, bus: u8, param: BusParam, value: f32);
    pub fn flush(&self);                            // push backlog, drain garbage
    // audio side: one thread at a time
    pub fn render(&self, out: &mut [f32], channels: usize);   // interleaved, channels 1 or 2
    pub fn stats(&self) -> StatsSnapshot;
}
pub struct StatsSnapshot { pub active: u32, pub stolen_total: u64, pub limiter_hits: u64, pub rejected: u64,
                           pub render_ns_last: u64, pub render_ns_max: u64 /*since last stats()*/,
                           pub backlog: usize, pub sources: u32, pub source_bytes: u64, pub threads: usize }
```
- Produces (`bus.rs`), the hook for plan 2: `pub enum BusParam { Gain = 0 }` and `pub struct Bus`. The bus has `fn prepare(&mut self, frames: usize)` (fills its internal per-frame pitch buffer `[f32; BLOCK]`; nothing to fill in plan 1) and `fn pitch(&self, frames: usize) -> Option<&[f32]>` (the slice for `BlockCtx.pitch`; always `None` in plan 1). The split is deliberate (index conflict C3): `prepare` returning a borrowed slice cannot be held for several buses while `process` later needs `&mut`. It also has `fn process(&mut self, l: &mut [f32], r: &mut [f32])`. In plan 1 that applies `Gain`, smoothed linearly over 10 ms toward its target; the default is 1.0.
- Produces (`limiter.rs`): `Limiter::new(sample_rate)`, `process(l, r) -> bool` (true if it reduced gain in this block). It is a stereo-linked peak limiter with threshold `0.891` (−1 dBFS), instant attack (gain = `min(current, 0.891 / peak)`), release time constant 150 ms, then `clamp(-1, 1)`. Non-finite samples are replaced by 0, and such a block counts as rejected.
- Produces (`denormal.rs`): `pub struct FtzGuard`. Its `new()` saves MXCSR and sets FTZ (bit 15) and DAZ (bit 6) on x86_64 through `core::arch::asm!` `stmxcsr`/`ldmxcsr`; `Drop` restores the saved value. It is a no-op on other architectures.

Algorithm decisions (the signatures leave these open):
- Commands use one `rtrb` ring of 16384 `Command`s, filled from the control side. When `push` fails, the command goes to a control-side `VecDeque` backlog, which may allocate because it is on the control thread. The backlog is pushed before any new command, on every control call and in `flush()`, so order is kept and nothing is dropped. `Command::Start` carries `SourceId`, not an `Arc`, so the audio thread does no reference counting.
- Sources: `add_source` allocates the id from the free list and pushes `Command::AddSource(id, Arc)` under the control mutex. Building the `Arc` happens before taking the mutex. The audio side keeps `Box<[Option<Arc<dyn Source>>]>` (`MAX_SOURCES`), a `u32` refcount per source and a retiring flag. `RemoveSource` marks the source retiring and puts every slot using it into the steal fade. Starts on a retiring or empty id are counted as `rejected`. When the refcount reaches 0, the `Arc` moves into a garbage ring (`rtrb`, 4096 entries) as `(id, Arc)`. If that ring is full, the move is retried in the next block. The control side drains the garbage ring, drops the `Arc` and returns the id to the free list.
- Per-instance envelope, applied by the engine and not by the source: a linear attack over `source.attack_ms()`, sustain at 1. On release with `Ramp { ms }`, a linear ramp to 0 over `ms`. With `Source`, the engine calls `source.release(v)` and keeps the envelope at 1 until `render` returns `n < frames`. The steal fade is linear from the current envelope to 0 over `STEAL_FADE_MS`. It always applies, whatever the release mode. At 0, or when the source ends, the slot is freed: removed from the handle map, the source refcount decremented, and the slot returned to the pool.
- Pan law: `gain_l = gain * min(1, 1 - pan)` and `gain_r = gain * min(1, 1 + pan)`, so the centre is unity on both channels. This keeps today's level, where the mono output was copied to both channels.
- Random start phase: an xorshift64* seeded from `cfg.seed` draws `random` in [0, 1) for each start.
- Block flow per `BLOCK` sub-block: 1. `FtzGuard`. 2. Drain commands. 3. Call `bus.prepare(frames)` on every bus, then collect `bus.pitch(frames)` for every bus into a `[Option<&[f32]>; MAX_BUSES]` (immutable borrows only, released before step 5). 4. Render every slot in `active_slots()` into a per-bus stereo accumulator, using the source into scratch, then envelope × `gain_l/r` multiply-add. 5. `bus.process` per bus. 6. Sum the buses, multiply by master. 7. Run the limiter. 8. Write interleaved output: stereo directly, or mono as `(l + r) / 2`. 9. Free finished slots. 10. Update stats with `render_ns` measured by `Instant` (no allocation).
- `AudioCell`: `UnsafeCell<Renderer>` plus `AtomicBool busy`. `render` does `busy.swap(true)`. If it was already set, it writes silence, counts `rejected` and returns. A drop guard clears the flag even on panic. `Engine` is `Send + Sync` through `unsafe impl` with a comment that names this invariant.
- `set_sample_rate` only changes ramp steps and `BlockCtx.sample_rate`. Instances keep playing. The Python core restarts held notes.

- [ ] **Step 1: Write the failing integration tests** in `tests/render.rs` (all use `EngineConfig { threads: 1, seed: 7, .. }`, 48 kHz)

```rust
#[test] fn single_table_440hz_peak_both_channels() // sine table 2048, rate 440/48000, gain 0.05: render 48000 frames after 0.1 s; DFT peak bin of L at 440 Hz; L == R sample for sample
#[test] fn center_pan_is_unity_and_full_pan_silences_the_other_side() // pan 0: rms(L) == rms(R) ≈ 0.05*0.9/sqrt(2) within 2 %; pan 1: L == 0
#[test] fn attack_ramps_from_zero() // first sample |x| < 0.05*0.9*(1/384)+1e-6 (8 ms at 48k)
#[test] fn release_frees_slot_after_release_time() // release; after 60 ms + one block: stats().active == 0 and output is 0
#[test] fn repress_during_release_sounds_two_instances() // start h1, release h1, start h2 same source: stats().active == 2 during h1's release
#[test] fn polyphony_limit_counts_sounding_and_releasing_only() // limit 4, start 6: active == 4, stolen_total == 2
#[test] fn steal_fade_has_no_click() // limit 1, sine gain 0.5; start second: max |x[n]-x[n-1]| over the block < 0.5*0.9*2π*440/48000 + 1/(8 ms * 48 kHz)*0.5
#[test] fn master_scales_output() // master 0.5 halves rms within 1 %
#[test] fn limiter_keeps_peaks_below_threshold_and_counts_hits() // a test Source that outputs a constant 1.0 and ignores `random` (TableSource randomises the start phase, so table instances are never "in phase"): 40 instances gain 0.05 (sum 2.0): max |x| <= 0.891 + 1e-4; limiter_hits > 0; with 1 instance (0.05) limiter_hits == 0
#[test] fn non_finite_source_output_is_silenced() // a test Source returning NaN: output all 0, rejected > 0
#[test] fn remove_source_fades_players_and_returns_the_id() // remove while playing: silent within 8 ms + one block; after flush() the next add_source reuses the id
#[test] fn commands_beyond_ring_capacity_are_kept_in_order() // 40000 start/release pairs before the first render: after renders + flush, backlog == 0 and active == 0
#[test] fn bus_gain_is_smoothed() // set_bus_param(0, Gain, 0.0): output reaches 0 after 10 ms, never steps more than 1/480 of the level per frame
#[test] fn mono_output_is_the_average_of_left_and_right() // channels = 1, pan 1 -> mono == 0.5 * L
#[test] fn ftz_guard_flushes_subnormals() // inside FtzGuard: black_box(1e-38f32) * black_box(1e-3) == 0.0; outside != 0.0
#[test] fn render_is_rejected_while_already_rendering() // simulate busy flag via a test hook: silence + rejected
```
`tests/no_alloc.rs` installs a `#[global_allocator]` that counts `alloc` and `dealloc` while a global `AtomicBool COUNTING` is set:
```rust
#[test] fn render_does_not_allocate_or_free() {
    // limit 256; add 4 sources; queue 300 starts (forces steals), 100 releases, remove_source(one in use), release_all
    COUNTING.store(true); for _ in 0..50 { engine.render(&mut out_512x2, 2); } COUNTING.store(false);
    assert_eq!(ALLOCS.load(), 0); assert_eq!(DEALLOCS.load(), 0);
    engine.flush(); // garbage dropped here, outside the counted window
}
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `cargo test --manifest-path native/organ_engine/Cargo.toml`
Expected: compile errors (Engine not defined).

- [ ] **Step 3: Implement** `command.rs`, `engine.rs`, `bus.rs`, `limiter.rs`, `denormal.rs`, `stats.rs` with the signatures and decisions above. `threads` is accepted and ignored until Task 4 (always single-threaded here).

- [ ] **Step 4: Run all crate tests and confirm they pass**

Run: `cargo test --manifest-path native/organ_engine/Cargo.toml; cargo test --release --manifest-path native/organ_engine/Cargo.toml`
Expected: all pass in both profiles.

- [ ] **Step 5: Commit**

```bash
git add native/organ_engine
git commit -m "feat(engine): lock-free command ring, source retirement, envelopes, buses, limiter, FTZ"
```

---

### Task 4: Parallel rendering on a fixed worker pool

**Model:** implementer Fable 5.2; reviewer Fable 5.2. Hand-written lock-free thread coordination on the audio path is the highest-risk code in the plan. A missed wake-up is an audible dropout that tests catch only by chance.

**Files:**
- Create: `native/organ_engine/src/pool.rs`
- Modify: `native/organ_engine/src/engine.rs` (step 4 of the block flow becomes parallel), `Cargo.toml` (`windows-sys` with the features that expose `AvSetMmThreadCharacteristicsW` and `SetThreadPriority`; check the feature names against the crate docs)
- Test: `native/organ_engine/tests/parallel.rs`; extend `tests/no_alloc.rs`

**Interfaces:**
- Consumes: Task 3 `Engine`, `EngineConfig.threads`.
- Produces: `WorkerPool::new(workers: usize) -> WorkerPool`, `pool.run(job: &(dyn Fn(usize /*worker index, 0 = audio thread*/) + Sync))`, which returns when every participant has finished, and `Drop`, which stops and joins the workers. `StatsSnapshot.threads` = workers + 1.

Decisions:
- With `threads = 0`, the worker count is `available_parallelism().saturating_sub(1).clamp(1, 7)`; otherwise it is `threads - 1`. `threads = 1` means no workers.
- Synchronisation: an `AtomicU64` epoch plus an `AtomicUsize` "done" counter. Each worker spins on the epoch for up to 50 µs, using `std::hint::spin_loop`, then `thread::park()`. The audio thread increments the epoch, `unpark()`s parked workers, does its own share, then spins until `done == workers`. No mutex and no condvar. Each worker calls `AvSetMmThreadCharacteristicsW("Pro Audio")` once at start on Windows (failure ignored) and holds an `FtzGuard` for its lifetime.
- Work split: the dense active list is cut into chunks of 32 slots, taken with an `AtomicUsize` chunk counter. Each participant renders into its own per-bus stereo accumulators, preallocated as `participants × MAX_BUSES × 2 × BLOCK` f32. The audio thread then sums the participants in fixed index order. Freeing finished slots stays single-threaded, after the join: workers only set a `finished` flag on their slots. Below 64 active slots the audio thread renders alone (`PARALLEL_MIN_ACTIVE = 64`).
- Slot data is accessed through raw pointers in workers. The chunk counter guarantees disjoint slots, and this must be documented next to the `unsafe` block.

- [ ] **Step 1: Write the failing tests**

```rust
// tests/parallel.rs
#[test] fn parallel_render_matches_single_thread() // same seed, 1500 instances over 6 buses, threads 1 vs 4: max |a-b| < 1e-5 over 20 blocks of 512
#[test] fn parallel_render_frees_finished_slots_exactly_once() // 1000 short releases across threads 4: active reaches 0, handle map empty (a later release of an old handle is a no-op)
#[test] fn below_threshold_runs_on_the_audio_thread_only() // 10 instances, threads 4: a test-only counter of worker jobs stays 0
#[test] fn engine_drop_joins_workers() // create and drop 20 engines with threads 4 within 2 s
#[test] #[ignore] fn perf_2000_instances_512_frames() // release build: prints p50/p99/max render_ns over 2000 blocks
// tests/no_alloc.rs: add render_does_not_allocate_with_workers (threads 4, 600 instances), same assertions as Task 3
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `cargo test --manifest-path native/organ_engine/Cargo.toml --test parallel`
Expected: FAIL (`parallel_render_matches_single_thread` differs only if the threads are not wired; the pool test fails to compile).

- [ ] **Step 3: Implement** `pool.rs` and the parallel step in `engine.rs`.

- [ ] **Step 4: Run all crate tests and confirm they pass**

Run: `cargo test --release --manifest-path native/organ_engine/Cargo.toml; cargo test --release --manifest-path native/organ_engine/Cargo.toml -- --ignored --nocapture perf_2000`
Expected: all pass, and the perf line prints p99 (record it in the commit message).

- [ ] **Step 5: Commit**

```bash
git add native/organ_engine
git commit -m "feat(engine): parallel voice rendering on a fixed spin-then-park worker pool"
```

---

### Task 5: PyO3 bindings

**Model:** implementer Opus 5.5; reviewer Opus 5.5. GIL release, buffer validation and `frozen`/`Sync` pyclass rules are easy to get subtly wrong.

**Files:**
- Modify: `native/organ_engine/src/py.rs`, `src/lib.rs`, `sound/native.py` (`create_engine` body)
- Test: `tests/sound/test_native_engine.py`

**Interfaces:**
- Consumes: Task 3/4 `Engine` (Rust).
- Produces (Python module `organ_engine`, `API_VERSION = 1`):

```python
API_VERSION: int; SOURCE_HASH: str
MAX_POLYPHONY: int  # 16384
SLOT_CAPACITY: int; MAX_SOURCES: int; MAX_BUSES: int  # 8
BUS_GAIN: int  # 0
class EngineStats:  # read-only attributes, same names as StatsSnapshot
    active: int; stolen_total: int; limiter_hits: int; rejected: int
    render_ns_last: int; render_ns_max: int; backlog: int; sources: int; source_bytes: int; threads: int
class Engine:  # #[pyclass(frozen)]
    def __init__(self, sample_rate: int, max_polyphony: int, threads: int = 0, seed: int | None = None) -> None
    def add_table(self, data, attack_ms: float = 8.0, release_ms: float = 60.0) -> int  # 1-D C-contiguous float32 buffer
    def remove_source(self, source_id: int) -> None
    def start(self, handle: int, source_id: int, bus: int, rate: float, gain: float, pan: float = 0.0) -> None
    def release(self, handle: int) -> None
    def release_all(self) -> None
    def set_master(self, value: float) -> None
    def set_max_polyphony(self, n: int) -> None
    def set_sample_rate(self, rate: int) -> None
    def set_bus_param(self, bus: int, param: int, value: float) -> None
    def flush(self) -> None
    def render(self, out) -> None  # writable C-contiguous float32, shape (frames, 1|2)
    def stats(self) -> EngineStats
    def close(self) -> None  # joins workers; later calls raise RuntimeError("engine closed")
```
- Produces: `sound.native.create_engine(sample_rate, max_polyphony) -> organ_engine.Engine`, which calls `load_native().Engine(sample_rate, max_polyphony)`.

Decisions:
- Every method that copies data or renders releases the GIL (`py.allow_threads`, renamed `py.detach` in pyo3 ≥ 0.26; use whichever the locked pyo3 provides). Buffers go through `pyo3::buffer::PyBuffer<f32>` (available under abi3 for 3.11+). `render` checks: not read-only, C-contiguous, `ndim == 2`, `shape[1] in (1, 2)`; any failure raises `ValueError`. Inside the GIL-free closure the pointer travels as `usize`. `add_table` copies into a `Box<[f32]>` with the GIL released, outside the control mutex.
- `seed=None` means a seed from the system time. `bus >= MAX_BUSES` raises `ValueError`. A `handle` of 0 raises `ValueError` (0 marks an empty map entry). `add_table` raises `ValueError` for a non-power-of-two length and `RuntimeError("too many sources")` for `EngineError::TooManySources`.
- `close()` is idempotent. `Engine` holds the Rust engine in `Option` behind an `AtomicBool closed` flag. The audio thread must have stopped before `close()`; the process guarantees this (Task 7).

- [ ] **Step 1: Write the failing tests** in `tests/sound/test_native_engine.py` (each takes the `native` fixture)

```python
def test_constants(native):
    assert native.MAX_POLYPHONY == 16384 and native.MAX_BUSES == 8 and native.BUS_GAIN == 0
def test_render_writes_stereo_440(native):  # sine table 2048 from sound.pipes.additive_table({1: 1.0})
    # start(1, sid, 0, 440/48000, 0.05); render 0.1 s then 1 s into np.zeros((48000, 2), np.float32)
    # rfft peak of out[:, 0] at 440 Hz; np.array_equal(out[:, 0], out[:, 1])
def test_render_rejects_bad_buffers(native):
    # float64, read-only, 1-D, 3 channels, non-contiguous -> ValueError
def test_render_releases_the_gil(native):
    # a Python thread increments a counter while render() runs 200 blocks of 4096 frames with 500 instances: counter advanced > 0
def test_release_then_active_drops_to_zero(native)
def test_handle_zero_and_bad_bus_raise(native)
def test_add_table_rejects_non_power_of_two(native)
def test_close_is_idempotent_and_blocks_later_calls(native)
def test_stats_render_ns_max_resets_on_read(native)
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python tools/build_engine.py; python -m pytest tests/sound/test_native_engine.py -v`
Expected: FAIL (`AttributeError: module 'organ_engine' has no attribute 'Engine'`).

- [ ] **Step 3: Implement** `py.rs` and `create_engine`.

- [ ] **Step 4: Rebuild, then run the tests and confirm they pass**

Run: `python tools/build_engine.py; python -m pytest tests/sound/test_native_engine.py tests/sound/test_native_loader.py -v`
Expected: all pass, none skipped.

- [ ] **Step 5: Commit**

```bash
git add native/organ_engine sound/native.py tests/sound/test_native_engine.py
git commit -m "feat(engine): PyO3 bindings with GIL-free render into the stream buffer"
```

---

### Task 6: NativeMixer, pipe layers, core changes; delete the numba mixer

**Model:** implementer Sonnet 5.5; reviewer Opus 5.5. The code is simple, but the multi-instance and close semantics change behaviour that the end-to-end tests depend on, so the review is stronger than the implementation.

**Files:**
- Create: `sound/sources.py`, `sound/native_mixer.py`
- Modify: `sound/pipes.py` (`VirtualPipe.layers`, `voice_id`), `sound/voice.py` (`_build` passes `voice_id=`), `sound/core.py`, `tests/sound/fakes.py` (`RecordingMixer.close`, `RecordingMixer.remove_sources`, `FakeNativeEngine`, import `DEFAULT_GAIN` from `sound.native_mixer`), `tests/sound/test_core.py`, `tests/sound/test_pipes.py`
- Delete: `sound/mixer.py`, `sound/kernel.py`, `tests/sound/test_mixer.py`, `tests/sound/test_kernel.py`
- Test: `tests/sound/test_native_mixer.py` (fake engine, no Rust), additions in `tests/sound/test_native_engine.py` (real engine)

**Interfaces:**
- Consumes: the Task 5 Python `Engine` API (or any object with the same methods).
- Produces (`sound/sources.py`):

```python
@dataclass(frozen=True)
class TableData:
    table: np.ndarray        # float32, power-of-two length
    attack_ms: float = 8.0
    release_ms: float = 60.0

@dataclass(frozen=True)
class Layer:
    source_key: Hashable          # one engine source per key (cached)
    build: Callable[[], object]   # returns source data (TableData now)
    rate: float                   # source-defined advance per output frame
    gain: float = 1.0
    pan: float = 0.0
```
- Produces (`sound/pipes.py`): `VirtualPipe(note, footage, sample_rate, params=None, *, voice_id: int | None = None)` (keyword-only; `sound.voice.Voice._build` passes its `voice_id`) and `VirtualPipe.layers(self) -> tuple[Layer, ...]`, which returns `(Layer(("table", self.voice_id, self.note, self), lambda: TableData(self.make_sound()), self.frequency / self.sample_rate),)`.
- **Source-key convention (index conflict C2; plans 4 and 7 follow it):** every owned source key is a tuple `(kind, voice_id, note, ...)`. The pipe object as the last element keeps two different pipes for the same `(voice, note)` apart (for example pipes built in tests without a voice id) without ever reusing a stale table. A voice's sources are freed with `NativeMixer.remove_sources(lambda k: k[1] == voice_id)`.
- Produces (`sound/native_mixer.py`):

```python
DEFAULT_GAIN = 0.05
Uploader = Callable[[Any, object], int]          # (engine, data) -> source id
UPLOADERS: dict[type, Uploader]                   # {TableData: engine.add_table(d.table, d.attack_ms, d.release_ms)}
def register_uploader(kind: type, upload: Uploader) -> None
class NativeMixer:   # used only from the engine control thread
    def __init__(self, engine, sample_rate: int, max_polyphony: int) -> None  # engine.set_sample_rate / set_max_polyphony
    def note_on(self, key: tuple[str, int, int], pipe, gain: float = DEFAULT_GAIN) -> None
    def note_off(self, key) -> None
    def release_all(self) -> None
    def set_master(self, value: float) -> None
    def set_max_polyphony(self, n: int) -> None
    def is_sounding(self, key) -> bool      # key has held handles
    @property
    def active_count(self) -> int           # engine.stats().active
    def bus_for(self, keyboard_id: str) -> int
    def remove_sources(self, predicate: Callable[[Hashable], bool]) -> int  # engine.remove_source for every cached key matching; forgets them; returns the count
    def close(self) -> None                 # release_all, remove every source it uploaded
```
Semantics: `note_on` ignores inaudible pipes. If the key still has held handles, they are released first (a restart). Then one new handle (an `itertools.count(1)`, never reused) is started per layer, and the tuple of handles is stored as the key's held handles. A re-press while the previous instance is still releasing therefore starts new handles and leaves the old ones to finish. `note_off` releases and forgets the key's handles. Sources are uploaded once per `Layer.source_key`, through `UPLOADERS[type(data)]`. `bus_for` gives keyboards bus 0, 1, ... in order of first use. From the eighth keyboard on, all share bus `MAX_BUSES - 1`.
- Core (`sound/core.py`): `SoundEngineCore.process` is removed. `_voice_removed` stops the voice's sounding keys, then calls `mixer.remove_sources(lambda k: k[1] == voice_id)` (when the mixer has it). `_voice_changed`, when type or footage changes (the voice's pipes are rebuilt), stops the voice's sounding keys, removes its sources the same way, then `_sync()` restarts held keys on the new pipes. Without this every rebuild leaks the old tables until `close()` (index conflict C2). When `_settings_changed` replaces the mixer for a new sample rate, it calls `old.close()` if the mixer has one. `_full_sync` also replaces the mixer (close the old one, take a new one from the factory) before rebuilding, so a profile change frees the previous profile's sources. `active_pipes` keeps reading `mixer.active_count`.
- `FakeNativeEngine` in `tests/sound/fakes.py` has every Task 5 `Engine` method. It records `(method, args)` in `calls` and returns increasing ids from `add_table`. `render(out)` fills `out` with `0.25` while at least one started handle is unreleased, and with 0 otherwise. `stats()` returns a `SimpleNamespace` with the `EngineStats` fields. `make_fake_engine(sample_rate, max_polyphony)` is a module-level factory, so it pickles for spawn.

- [ ] **Step 1: Write the failing tests**

```python
# tests/sound/test_native_mixer.py (FakeNativeEngine, no Rust)
def test_table_uploaded_once_per_pipe():           # two note_on of the same pipe object -> one add_table call
def test_note_on_starts_one_handle_per_layer_with_bus_rate_gain():
    # key ("GO", 1, 60), principal 8' at 48k: ("start", (1, sid, 0, pipe.frequency/48000, 0.05, 0.0))
def test_repress_during_release_starts_a_new_handle():
    # note_on(k), note_off(k), note_on(k): handles 1 then 2; release(1) recorded; 1 never released twice
def test_note_on_on_a_held_key_restarts_it():      # release(1) then start(2)
def test_inaudible_pipe_starts_nothing():
def test_buses_follow_first_use_and_cap_at_last_bus():  # 9 keyboards -> buses 0..7, 9th == 7
def test_close_releases_and_removes_every_uploaded_source():
def test_unknown_source_data_type_raises_type_error():
def test_remove_sources_removes_only_matching_keys():  # two voices; remove_sources(lambda k: k[1] == 1) -> remove_source only for voice 1's ids; count returned; a later note_on re-uploads
# tests/sound/test_core.py
def test_full_sync_replaces_and_closes_the_mixer():   # factory.created[-2].closed is True
def test_new_rate_closes_the_old_mixer():
def test_voice_removed_frees_its_sources():            # RecordingMixer records remove_sources; the predicate matches ("table", v, n, p) only for v
def test_type_change_frees_the_old_sources_and_restarts_held_notes():  # order: note_off, remove_sources, note_on
# tests/sound/test_pipes.py
def test_layers_describe_one_table_at_the_pipe_frequency():
# tests/sound/test_native_engine.py (real engine)
def test_native_mixer_principal_level_matches_the_old_kernel(native):
    # note 60 principal 8' at 48k, 1 s after attack: rms(L) within 2 % of 0.05 * rms(table)
def test_native_mixer_repress_during_release_sounds_two_instances(native):  # stats().active == 2 within release
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/sound -v`
Expected: FAIL on the new tests (`ModuleNotFoundError: sound.native_mixer`).

- [ ] **Step 3: Implement** the files, update `RecordingMixer` (add `close()` setting `self.closed = True`, drop `process`), delete the numba files and their tests, and remove `test_process_delegates_to_mixer` from `test_core.py`.

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `python -m pytest tests/sound -v`
Expected: all pass. `test_process.py` may still fail at this point because it imports `sound.kernel`; Task 7 rewrites it. That failure is expected in this task only, and the reviewer accepts it.

- [ ] **Step 5: Commit**

```bash
git add sound tests/sound
git rm sound/mixer.py sound/kernel.py tests/sound/test_mixer.py tests/sound/test_kernel.py
git commit -m "feat(sound): NativeMixer with multi-instance pipes; drop the numba mixer"
```

---

### Task 7: Engine process: control thread, stereo callback, in-process reopen

**Model:** implementer Opus 5.5; reviewer Opus 5.5. A three-thread state machine around a live stream, where a wrong order means a deadlock or a dead engine.

**Files:**
- Modify: `sound/process.py` (rewrite), `sound/protocol.py`, `sound/entry.py`, `tests/sound/fakes.py` (`FakeAudioBackend` adapts to the new `open` signature), `tests/sound/conftest.py` (drop `NUMBA_CACHE_DIR`)
- Test: `tests/sound/test_process.py` (rewrite expectations)

**Interfaces:**
- Consumes: Task 6 `NativeMixer`, `make_fake_engine`; Task 1 `NativeEngineUnavailable`; Task 5 `create_engine`.
- Produces (`sound/protocol.py`):

```python
@dataclass(frozen=True)
class AudioConfigChanged:      # app -> engine: reopen with these (device, buffer, driver)
    device: str | None
    buffer_size: int
    driver: str
@dataclass(frozen=True)
class StreamStatus:            # engine -> app, after every open attempt
    open: bool
    error: str | None
    driver: str
@dataclass(frozen=True)
class Stats:
    active_pipes: int
    underruns: int
    limiter_active: bool = False   # limiter_hits rose since the previous Stats
```
- Produces (`sound/process.py`): `run_sound_process(inbox, outbox, settings, backend_factory=None, engine_factory=None) -> None`, where `engine_factory(sample_rate, max_polyphony)` defaults to `sound.native.create_engine`. `AudioBackend.open(device, sample_rate, buffer_size, render: Callable[[np.ndarray], None], exclusive: bool = False) -> None`, where `render` fills the stream's `outdata` (frames × channels float32) in place. `SoundDeviceBackend` opens `channels = min(2, max_output_channels)`. In its callback it counts `status.output_underflow`, then calls `render(outdata)`; on an exception it counts an underrun and calls `outdata.fill(0)`. `sound.entry.run(inbox, outbox, settings, backend_factory=None, engine_factory=None)` passes through and still imports `sound.process` lazily.

Thread model (process docstring):
- **Main thread:** stages, engine and core creation, every `backend.open`/`close`, `StreamStatus`, `Ready`, `Stats` every `STATS_INTERVAL` (0.25 s), and `engine.flush()` on every loop turn. It is the only writer to the outbox.
- **Control thread** (replaces the reader): `inbox.poll(0.1)` / `recv`, then `core.handle(msg)`. It is the only thread that touches the core and `NativeMixer`. `SettingsChanged` with a new sample rate and `AudioConfigChanged` record a reopen request and wake the main thread. `Shutdown` or `EOFError` stops the process.
- **Audio callback:** `engine.render(outdata)` only.
- At start: `sys.setswitchinterval(0.001)`, so the control thread holding the GIL cannot delay the callback by the default 5 ms.

- **Idle command pump** (index conflict C4; plan 4 relies on it and does not add its own): the engine drains its command ring only inside `render`, so with the stream closed (a failed open or reopen) `remove_source`, `release_all` and `flush` would never take effect and freed memory would never return. While no stream is open, the main thread calls `engine.render(idle_buf)` once per loop turn (`IDLE_PUMP_FRAMES = 256`, `idle_buf = np.zeros((IDLE_PUMP_FRAMES, 2), np.float32)` allocated once, output discarded), then `engine.flush()`. The loop turn is at most 50 ms while the stream is closed. The pump never runs while a stream is open (only the PortAudio callback renders then), and it stops before every `backend.open`, which runs on the same thread.

Startup sequence: `Stage("Starting sound process", 0.1)`. Then the engine is created; on `NativeEngineUnavailable` or any exception, the process sends `Failed(str(exc))` and returns. Then `Stage("Loading sound engine", 0.3)`, core creation with `NativeMixer` and the initial `SettingsChanged`, `Stage("Opening audio device", 0.8)`, the open attempt and `StreamStatus(ok, error, driver)`, and finally `Ready()`, whether the open succeeded or not. A failed open never ends the process: it stays alive and silent until `AudioConfigChanged` or `Shutdown`. Order on shutdown: backend close, then `engine.close()`.

- [ ] **Step 1: Rewrite the tests** in `tests/sound/test_process.py`. The `Harness` passes `engine_factory=make_fake_engine` (no Rust needed) and pulls audio with `out = np.zeros((frames, 2), np.float32); backend.callback(out)`.

```python
STAGES = [Stage("Starting sound process", 0.1), Stage("Loading sound engine", 0.3), Stage("Opening audio device", 0.8)]
def test_stages_stream_status_then_ready():   # received == STAGES + [StreamStatus(True, None, "shared"), Ready()]
def test_open_failure_reports_status_and_stays_alive():
    # STAGES + [StreamStatus(False, "no such device", "shared"), Ready()]; thread still alive; Shutdown ends it
def test_reopen_failure_keeps_process_alive_and_recovers():
    # backend fails the 2nd open only: send AudioConfigChanged("B", 256, "shared") -> StreamStatus(False, ...)
    # then AudioConfigChanged("C", 256, "shared") -> StreamStatus(True, None, "shared"); a held note still renders 0.25 (no FullSync sent)
def test_audio_config_change_reopens_without_touching_the_core():
    # opens == [("Out", 48000, 256), ("New", 48000, 1024)]; engine calls contain no release_all/remove_source
def test_new_sample_rate_reopens_backend():           # as today, with StreamStatus after it
def test_note_after_full_sync_produces_stereo_audio():  # out.shape == (256, 2), both channels 0.25
def test_exclusive_driver_is_passed_to_the_backend():   # as today
def test_missing_native_module_sends_failed():
    # engine_factory raises NativeEngineUnavailable("... python tools/build_engine.py"): STAGES[:1] + [Failed(that text)]; thread ends
def test_render_exception_outputs_silence_and_counts_underrun():  # fake engine.render raises once
def test_idle_pump_drains_commands_while_the_stream_is_closed():
    # backend fails to open; the fake engine records render calls from the main thread and flush calls; both > 0 within 0.5 s
def test_no_idle_pump_while_the_stream_is_open():      # render is called only by the backend callback
def test_stats_carry_active_pipes_and_limiter_flag():
    # fake stats: active 1, limiter_hits 0 then 3 -> Stats(1, 0, False) then Stats(1, 0, True)
def test_stats_arrive_several_times_per_second():      # as today
@pytest.mark.slow @pytest.mark.parametrize("target", [run_sound_process, entry_run])
def test_real_spawned_process_starts_and_shuts_down(target):  # args (..., make_fake_backend, make_fake_engine)
def test_backend_passes_wasapi_exclusive_settings / test_backend_exclusive_without_wasapi_raises:  # as today, new open signature
def test_backend_callback_renders_into_outdata_in_place():   # fake sd stream: callback(outdata, frames, None, status) -> render got the same array object
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/sound/test_process.py -v`
Expected: FAIL (`ImportError: StreamStatus` and others).

- [ ] **Step 3: Implement** the protocol additions, the process rewrite (removing `configure_numba_cache`, `default_numba_cache_dir` and `warm_up_kernel`) and the `entry.run` pass-through.

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `python -m pytest tests/sound -v`
Expected: all pass, including the slow spawned ones.

- [ ] **Step 5: Commit**

```bash
git add sound tests/sound
git commit -m "feat(sound): control thread, stereo in-place render, in-process stream reopen"
```

---

### Task 8: SoundService in-process reopen and fallback; limiter lamp

**Model:** implementer Sonnet 5.5; reviewer Sonnet 5.5. The work is Qt service wiring against a fixed protocol, with the existing fake-process test style.

**Files:**
- Modify: `organizer/services/sound_service.py`, `organizer/ui/panels/engine_panel.py`, `organizer/styles/main.qss`
- Test: `tests/test_sound_service.py`, `tests/test_engine_panel.py`, `tests/test_sound_entry.py`

**Interfaces:**
- Consumes: Task 7 `AudioConfigChanged`, `StreamStatus`, `Stats.limiter_active`.
- Produces (`SoundService`):
  - `limiter_changed = Signal(bool)`, emitted only when `Stats.limiter_active` changes.
  - `plays_locally() -> bool`: `settings.enabled` and the engine is not blocked by `ORGANIZER_DISABLE_SOUND` (blocked = the env var is set and no `process_factory` was injected). Task 9 relies on it, and the plan that adds the engine mode replaces its body.
  - `_ready: bool`, set on `Ready` and cleared on teardown. `sync_registry`/`sync_structure`/`sync_drawn`/`release_all` and the note queue depend on `_ready`, not on `status == RUNNING`, so the registry is mirrored even while the stream is down.
  - Status: RUNNING iff `_ready` and the last `StreamStatus.open`. On `StreamStatus(open=False)`: if the saved driver is `wasapi-exclusive`, `_fallback_to_shared` saves `shared`, emits `driver_fallback(error)` and sends `AudioConfigChanged(device, buffer_size, "shared")`, with no restart. Otherwise the service sets ERROR and emits `error_occurred(error)`, but keeps the session.
  - `apply_settings` with a live session: a change of `(device, buffer_size, driver)` sends `AudioConfigChanged(...)` instead of `restart()`. A change of `(sample_rate, max_polyphony, master_volume)` then sends `SettingsChanged` as today. Without a session (fatal `Failed`, or never started), today's start and retry rules stay. The `start()` exception path keeps today's restart-based fallback, because no process exists to reopen.
- Produces (Engine tab): a `QLabel#engine-limiter` with text "Limiter", in the status area, with dynamic property `active` set to `"true"`/`"false"` and repolished on `limiter_changed`. QSS: `QLabel#engine-limiter[active="true"] { color: {{warning}}; }` and `[active="false"] { color: {{text_secondary}}; }`. No theme defines `text_muted` (index conflict C5); `text_secondary` exists in every `organizer/themes/*/colors.json`.

- [ ] **Step 1: Update and add the tests**

```python
# tests/test_sound_service.py: the FakeProcess outbox now scripts StreamStatus + Ready
def test_start_reports_running_after_stream_status_and_ready(setup)
def test_device_change_reopens_in_process_without_full_sync(setup):
    # apply_settings(device="New"): len(processes) == 1; sent ends with AudioConfigChanged("New", 512, "shared"); no new FullSync
def test_driver_change_reopens_in_process(setup)
def test_exclusive_failure_falls_back_to_shared_in_process(setup):
    # StreamStatus(False, "busy", "wasapi-exclusive") -> fallbacks == ["busy"], store driver == "shared",
    # AudioConfigChanged(..., "shared") sent, len(processes) == 1
def test_shared_stream_failure_is_an_error_but_keeps_the_session(setup):
    # status "error", error_occurred("gone"), session alive; then a device change -> StreamStatus(True) -> "running"
def test_registry_is_synced_while_the_stream_is_down(setup):  # Ready after StreamStatus(False): FullSync sent
def test_limiter_changed_emitted_on_change_only(setup)       # Stats(1,0,False),(1,0,True),(1,0,True),(1,0,False) -> [True, False]
def test_plays_locally_follows_enabled_and_disable_env(tmp_path, monkeypatch)
# delete/replace: test_device_change_restarts_with_full_sync, test_driver_change_restarts_the_engine,
#                 test_exclusive_failure_falls_back_to_shared (restart variant), test_fallback_start_exception stays
# tests/test_engine_panel.py
def test_limiter_lamp_follows_the_service(...)               # property "active" toggles
# tests/test_sound_entry.py
# parent assertions: "numba", "numpy" and "organ_engine" not in sys.modules (import and spawn; index conflict C15); delegation test passes engine_factory too
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/test_sound_service.py tests/test_engine_panel.py tests/test_sound_entry.py -v`
Expected: the new tests FAIL.

- [ ] **Step 3: Implement** the service and panel changes.

- [ ] **Step 4: Run the full suite**

Run: `python -m pytest -q`
Expected: only the three known failures.

- [ ] **Step 5: Commit**

```bash
git add organizer tests
git commit -m "feat(sound): in-process stream reopen and driver fallback; limiter lamp"
```

---

### Task 9: Work without the Hauptwerk host port

**Model:** implementer Opus 5.5; reviewer Fable 5.2. This touches the confirmation flow, where the spec's anti-goal is "zepsucie obecnego sterowania MIDI i potwierdzeń". The review needs the strongest model.

**Files:**
- Modify: `organizer/services/midi_components/engine_adapter.py`, `organizer/services/midi_service.py`, `midi/communication_driver.py` (`panic(..., include_host=True)`), `midi/README.md`, `organizer/ui/panels/generals_panel.py`, `organizer/ui/panels/profiles_panel.py`, `organizer/ui/main_window.py`, `organizer/ui/panels/engine_panel.py` (an `enabled` toggle refreshes `Panel.GENERALS`)
- Test: `tests/test_host_optional.py`; extend `tests/test_generals_availability.py`

**Interfaces:**
- Consumes: Task 8 `SoundService.plays_locally()`.
- Produces:
  - `EngineAdapter(..., host_available: Callable[[], bool] | None = None, host_optional: Callable[[], bool] | None = None)`, with defaults `lambda: True` and `lambda: False`, so existing callers and tests behave as today. Helper `_host_skipped() -> bool` = `host_optional() and not host_available()`. Both predicates are called on engine threads and must only read attributes.
  - `EngineAdapter._unawaited(key)` returns `route.unawaited | ({HOST} & route.confirmers)` when `_host_skipped()`. `request_change` then drops the host (its ports are down), so voices, couplers, Generals with `host_confirms`, Swell/Crescendo values with `host_confirms` and derived Crescendo/General changes apply model-only with no `on_error`.
  - When `_host_skipped()`: `send_host` sends nothing and returns `False`; `send_state` and `notify_off` remove `HOST` from their target set and return `True` only if a target is left; `panic_registers_off`/`panic_keyboards_off` call `engine.panic(..., include_host=False)`.
  - `MidiCommunicationDriver.panic(controls=(), raw=(), *, release_holds=False, include_host=True)`: with `include_host=False`, neither controls nor raw messages go to the host.
  - `MidiService.set_local_sound(predicate: Callable[[], bool]) -> None` stores the predicate (default `lambda: False`). `attach_engine` passes `host_available=self.host_available` and `host_optional=lambda: self._local_sound()`. `MidiService.release_voice` skips the host send when the adapter's `_host_skipped()` is true. `MidiService.registers_available() -> bool` = `host_available() or self._local_sound()`.
  - `GeneralsPanel._render_generals` uses `self.midi_service.registers_available()` when the service has it, and falls back to `host_available()` (`getattr`, so the test fake keeps working).
  - `MainWindow.__init__` calls `self.midi_service.set_local_sound(self.sound_service.plays_locally)` right after the sound service is built.
  - `ProfilesPanel._show_virtual_midi_unavailable(detail)`: when `self.sound_service.plays_locally()`, no modal warning. Instead `statusBar().showMessage("Hauptwerk ports not found; the built-in sound engine plays on its own. " + detail, 10000)`. Otherwise the warning is unchanged.

- [ ] **Step 1: Write the failing tests** in `tests/test_host_optional.py`. Each uses `MidiService(organ, rtmidi_module=FakeRtMidi(["Keys"]))` (no ORGANizer ports, so `virtual_midi_error` is set after `driver.start()`), collects `error_occurred`, and waits with `tests.fakes.wait_until`.

```python
def test_host_confirmed_voice_applies_model_only_when_host_down_and_engine_on(tmp_path):
    # assignment voice host_confirms=True; set_local_sound(lambda: True); set_voice_enabled(v, True)
    # -> state applied, errors == []
def test_host_down_and_engine_off_keeps_todays_error(tmp_path):
    # same without set_local_sound -> state unchanged and one "Cannot change ..." error
def test_general_and_crescendo_apply_without_host_when_engine_on(tmp_path):
    # trigger a General with two voices; Crescendo stage 1 via its value: effective voices on, errors == []
def test_startup_state_and_cancelers_send_nothing_to_a_missing_host(tmp_path):
    # send_state / send_host / notify_off with host skipped: no errors, return values per Interfaces
def test_panic_skips_the_host_when_it_is_down_and_engine_on(tmp_path):  # errors == []
def test_release_voice_skips_a_missing_host(tmp_path)
def test_host_up_behaviour_is_unchanged_with_engine_on(tmp_path):
    # ports present + set_local_sound(lambda: True): host_confirms voice still waits for the mirror (pending until echo)
# tests/test_generals_availability.py
def test_engine_on_makes_registers_available_without_host(tmp_path):
    # fake midi service with registers_available() -> True while host_available() -> False: no "(Unavailable)" labels for voices on keyboards
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/test_host_optional.py tests/test_generals_availability.py -v`
Expected: the new tests FAIL (`AttributeError: set_local_sound`).

- [ ] **Step 3: Implement** the interfaces above, and document `include_host` in `midi/README.md`.

- [ ] **Step 4: Run the full suite**

Run: `python -m pytest -q`
Expected: only the three known failures, and every existing confirmation test unchanged.

- [ ] **Step 5: Commit**

```bash
git add organizer midi tests
git commit -m "feat: registers, Generals and Crescendo work without the host port when the engine plays"
```

---

### Task 10: End-to-end test port, performance test, dropout measurement, default polyphony

**Model:** implementer Sonnet 5.5; reviewer Opus 5.5. The measurements run on the user's machine and decide a default, so the reviewer checks the numbers against the rule below.

**Files:**
- Modify: `tests/test_sound_end_to_end.py` (real `SoundEngineCore` + `NativeMixer` + `organ_engine.Engine`, skipped without the module; remove `NUMBA_CACHE_DIR`), `sound/settings.py` (default `max_polyphony`), tests that assert the old default 256
- Create: `tests/sound/test_engine_perf.py`, `tools/engine_dropout_check.py`
- Modify: `sound/README.md` (a "Measurements" section)

**Interfaces:**
- Consumes: everything above.
- Produces: `tools/engine_dropout_check.py main(argv) -> int` with `--buffer N` (default 512), `--voices N` (default 2000), `--seconds S` (default 60), `--device NAME`, `--driver shared|wasapi-exclusive`, `--rate 48000` and `--audible` (master 0.2; the default is master 0.0, so it is silent). It opens a real stream through `SoundDeviceBackend`, starts `--voices` instances, and prints `underruns=<n> p99_render_ms=<x> max_render_ms=<y> threads=<t>`. The exit code is 0 when `underruns == 0`.

Load used by both the perf test and the tool: 200 table sources of 65536 float32 (a sum of 8 harmonics). That is 52 MB, so memory reads look like sample playback rather than cache-resident 2048-sample tables. Instance `i` uses source `i % 200`, bus `i % 6`, rate `(0.5 + (i % 97) * 0.0155) / 65536` (fractional positions, so interpolation always runs), gain 0.0005 and pan `((i % 21) - 10) / 10`.

- [ ] **Step 1: Port the end-to-end test.** The rig's `core` uses `lambda rate, poly: NativeMixer(engine, rate, poly)`. `spectrum()` renders through `engine.render` into `(frames, 2)` and analyses the left channel. The FFT assertions keep today's values. Add `test_left_and_right_are_identical_for_centred_pipes(rig)`. The module begins with a `native` fixture that skips.

- [ ] **Step 2: Write the perf test** `tests/sound/test_engine_perf.py`, skipped unless `ORGANIZER_PERF=1`:

```python
def test_2000_stereo_interpolated_pipes_fit_half_a_512_buffer(native):
    # Engine(48000, 2000, seed=1); load as above; render 2020 blocks of (512, 2); drop the first 20
    period_ms = 512 / 48000 * 1000   # 10.667
    assert p99_ms < 0.5 * period_ms and max_ms < period_ms
    assert engine.stats().active == 2000
```

- [ ] **Step 3: Run the end-to-end and perf tests**

Run: `python -m pytest tests/test_sound_end_to_end.py -v; $env:ORGANIZER_PERF=1; python -m pytest tests/sound/test_engine_perf.py -v -s; Remove-Item Env:ORGANIZER_PERF`
Expected: PASS. Record p50/p99/max.

- [ ] **Step 4: Measure on the real device**

Run: `python tools/engine_dropout_check.py --buffer 512 --voices 2000`, then `--buffer 256 --voices 1000` and `--buffer 128 --voices 500`, each with `--driver shared` and with `--driver wasapi-exclusive`.
Expected: each prints its line. Write all six lines, the date and the machine (CPU, cores) into `sound/README.md` under "Measurements".

- [ ] **Step 5: Set the default polyphony by this rule**

If the 512/2000 run had 0 underruns in shared mode, `SoundSettings.max_polyphony = 2048`; otherwise `1024`. Saved settings files keep their stored value (no migration). Update the tests that assert 256 as the default.
If any 128- or 256-frame run reports underruns while its p99 render time is below 50 % of the period, the Python callback path (not the Rust render) is the bottleneck. Do not move the stream to Rust in this plan: write "Stream in Python: dropouts at <buffer>" in the task report so the controller raises it with the user (spec 2: "jeśli są, strumień przechodzi do Rusta").

- [ ] **Step 6: Run the full suite**

Run: `python -m pytest -q`
Expected: only the three known failures.

- [ ] **Step 7: Commit**

```bash
git add tests sound tools
git commit -m "test(sound): end-to-end on the Rust engine, 2000-voice perf test, dropout measurements; raise default polyphony"
```

---

### Task 11: Remove numba everywhere; documentation

**Model:** implementer Sonnet 5.5; reviewer Haiku 5.5. The task is a mechanical sweep plus documentation, and the grep in Step 1 is the check.

**Files:**
- Modify: `requirements.txt` (remove `numba`), `CLAUDE.md`, `README.md`, `sound/README.md`, `organizer/services/sound_service.py` (docstring mentions of numba/numpy), `tests/sound/conftest.py`

- [ ] **Step 1: Confirm nothing references numba**

Run: `git grep -n -i -e numba -e NUMBA_CACHE -e configure_numba_cache -e "sound.kernel" -e "sound.mixer" -- . ':!docs'`
Expected: no output after the edits. Before the edits it lists the files to fix.

- [ ] **Step 2: Update the docs**

`CLAUDE.md`, under Commands: add `python tools/build_engine.py` (build plus local install into `native/organ_engine/build/site`), `python tools/build_engine.py --check`, `cargo test --manifest-path native/organ_engine/Cargo.toml`, the `ORGANIZER_PERF=1` perf test, and the rule that `tests/sound` engine tests skip without a build and fail on a stale build. In the `sound/` architecture section, replace the numba and mixer text with: `native/organ_engine` (Rust crate, module `organ_engine`), `sound/native.py`, `sound/native_mixer.py`, `sound/sources.py`, the process thread model (main/control/audio/workers), `AudioConfigChanged`/`StreamStatus`, `Stats.limiter_active`, and the in-process reopen and fallback. In the sound service paragraph, add `plays_locally()`/`set_local_sound`/`registers_available` and the host-skipped rules. `README.md` gets the Engine tab text (the "compiling kernel" wording and the numba cache line go), the build prerequisite and the limiter lamp. `sound/README.md` gets the new module list. Keep the measurements from Task 10.

- [ ] **Step 3: Run the full suite and the crate tests**

Run: `python -m pytest -q; cargo test --release --manifest-path native/organ_engine/Cargo.toml`
Expected: only the three known pytest failures; cargo passes.

- [ ] **Step 4: Commit**

```bash
git add -A requirements.txt CLAUDE.md README.md sound tests organizer
git commit -m "docs: Rust engine build and architecture; remove numba"
```

---

## Execution models

- **Controller session:** Opus 5.5. It dispatches, reads reports and reviews, and does Task 0 with the user. The hard reasoning sits in the Fable tasks and the Fable reviews.
- **Per task:** see each task's **Model:** line (implementer; reviewer).
- **Final whole-branch review:** Fable 5.2. It should look specifically for allocations, locks or `Arc` drops on the audio path, races in `pool.rs`, and changes to the MIDI confirmation behaviour when the host is up.
- **Fallback when Fable 5.2 is unavailable:** Opus 5.5 everywhere this plan names Fable. Where Fable is both implementer and reviewer (Task 4), add a second, independent Opus 5.5 review with a fresh context.

---

## Interfaces for later plans

### Boundary

- Python module `organ_engine` (Rust crate `native/organ_engine`), loaded only in the engine process through `sound.native.load_native()`. The app process never imports it (`tests/test_sound_entry.py`). Any boundary change bumps `API_VERSION` (Rust) and `sound.native.REQUIRED_API_VERSION` together.
- `organ_engine.Engine`: the methods of Task 5. A later plan adds methods; it never changes the meaning of existing ones.

### Threads

| Thread | May call |
|---|---|
| Engine control thread (`sound.process`) | `SoundEngineCore.handle`, `NativeMixer.*`, every `Engine` control method |
| Loader threads (plan 4) | `Engine.add_*` / `remove_source` / `flush` only (never note commands) |
| Main thread (`sound.process`) | backend open/close, `Engine.flush`, `Engine.stats` |
| PortAudio callback | `Engine.render` only |
| Rust workers | internal |

Control methods serialise on a mutex that the audio thread never takes. Note commands (`start`/`release`/`release_all`) must come from the control thread only, so their order matches the core's decisions. A source id returned by `add_*` can be used in any `start` issued after the call returns, because the ring keeps the order.

### Adding a pipe source type (plan 4 sample, plan 7 multi-table synth)

1. Rust: implement `Source` (`source.rs`). Per-instance state goes in `VoiceState.pos/rate/aux/aux_i`; if more is needed, extend `VoiceState` (plain data, fixed size) and bump `API_VERSION`. Return `ReleaseMode::Source` for a sampler, which crossfades into its release sample itself (`release()` is called on key up; return `n < frames` from `render` when done). The engine still applies attack, steal fade, gain, pan, bus and limiter. Read `ctx.pitch` (per-frame ratio, `None` = 1.0) to honour tremolo.
2. Rust: add an `Engine` method that builds the `Arc<dyn Source>` from Python data with the GIL released and outside the control mutex, then calls `Engine::add_source`. Examples: `add_sample(attack: buffer, loop_start, loop_end, release: buffer, crossfade_frames, bits, ...)` or `add_multitable(tables: list[buffer], envelopes: buffer, ...)`. Memory locking (plan 4, `VirtualLock`) happens there, on the calling thread. `bytes()` feeds `EngineStats.source_bytes`.
3. Python: a data class next to `TableData` in `sound/sources.py`, `register_uploader(ThatData, lambda engine, d: engine.add_xxx(...))` in `sound/native_mixer.py`, and a pipe class whose `layers()` returns one `Layer` per sounding pipe. A mixture has several layers; each layer is one polyphony unit and one handle. `Layer.rate` is the source-defined advance per output frame. For a sample that is `f_target / f_recorded * sr_sample / sr_out`, which is how tuning and temperament (plan 2) and the sample rate fold into a single number.
4. Plan 7's live parameter changes on held notes: add `Engine.set_instance_param(handle, param, value)` (a new `Command`) or replace the source (`add_*` + start new + release old). Both fit the ring.

### Loader-to-audio handoff (plan 4)

A loader thread reads and decodes files, calls `engine.add_sample(...)`, which copies into Rust-owned memory and publishes over the ring, then checks a cancel flag between pipes. The audio thread only ever sees finished `Arc`s and never touches the disk. Unloading uses `remove_source`: players fade within `STEAL_FADE_MS`, and the memory is freed on the control side in `flush()`, which the main loop calls every 0.1 s. `NativeMixer.close()` does this for a whole profile on `FullSync`. While no stream is open, the main thread's idle pump (Task 7, `IDLE_PUMP_FRAMES`) renders into a discarded buffer and flushes, so commands and garbage still drain; plan 4 reuses it and does not add its own. `NativeMixer.remove_sources(predicate)` (Task 6, keys `(kind, voice_id, note, ...)`) frees every source of one voice; plans 4 and 7 reuse it with `lambda k: k[1] == voice_id`. `EngineStats.sources/source_bytes` report the load.

### Per-keyboard modulation (plan 2)

Each keyboard maps to a bus (`NativeMixer.bus_for(keyboard_id)`, `MAX_BUSES = 8`). Plan 2 adds `BusParam` values (for example `SwellLevel`, `SwellCutoff`, `TremoloRate`, `TremoloDepth`, `TremoloOn`) and handles them in `Bus::set_param`. `Bus::prepare(frames)` fills the per-frame pitch ratio buffer (the tremolo LFO) and returns nothing; `Bus::pitch(frames) -> Option<&[f32]>` hands it to sources (`None` = 1.0), and `Bus::process(l, r)` applies smoothed gain, the low-pass and tremolo amplitude to the bus sum. Python sends them with `Engine.set_bus_param(bus, param, value)` from the control thread. The protocol gains app-to-engine messages (for example `KeyboardModulation(keyboard_id, swell: float | None, tremolo: bool)`), which `SoundEngineCore` translates through `bus_for`.

### Protocol after plan 1

- App to engine: `VoiceAdded`, `VoiceChanged`, `VoiceRemoved`, `KeyboardsChanged`, `DrawnState`, `NoteEvent`, `SettingsChanged(sample_rate, max_polyphony, master_volume)`, `AudioConfigChanged(device, buffer_size, driver)`, `ReleaseAll`, `Shutdown`, `FullSync` (replaces the mixer, so it frees the previous profile's sources).
- Engine to app: `Stage`, `Failed` (fatal; the process ends), `StreamStatus(open, error, driver)` (after every open attempt), `Ready` (once per process, after the first open attempt), `Stats(active_pipes, underruns, limiter_active)`.
- Planned additions: plan 2 adds tuning and temperament (sent with `SettingsChanged` or a new `TuningChanged`) and keyboard modulation; plan 4 adds load progress and cancel (`LoadProgress(done, total, bytes)`, `LoadCancel`, `LoadFinished(errors)`).

### App-side hooks

- `SoundService.plays_locally()` is the single "the built-in engine is meant to play" predicate (Task 8). The plan that introduces `OrganState.engine_mode` changes its body to `state.engine_mode != "off"` (plus the `enabled` migration). Everything that depends on "work without Hauptwerk" follows automatically through `MidiService.set_local_sound`.
- `SoundService.limiter_changed(bool)` drives the Engine tab lamp.
