# Sound Engine Prototype Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** ORGANizer plays its own synthesized organ sound: every app voice has a mirror voice in a separate sound process, keys sound all drawn voices at footage-scaled pitch, with polyphony management, an "Engine" tab and a startup progress dialog.

**Architecture:** A Qt-free `sound/` package (pipe models, mirror voices, one Numba mixing kernel, protocol, engine core, process entry) is driven by `organizer/services/sound_service.py`, which owns the `multiprocessing` process, mirrors voice registry and applied voice state, and receives keyboard notes from a new tap in the MIDI driver. The audio callback lives in the sound process only.

**Tech Stack:** Python 3.11+, numpy (float32), numba (`@njit(cache=True)`), sounddevice, multiprocessing (spawn), PySide6, pytest.

**Spec:** `docs/superpowers/specs/2026-11-07-sound-engine-design.md` (read it first; CLAUDE.md describes the existing app).

## Global Constraints

- Audio buffers and tables are `np.ndarray` of `np.float32`; all hot numerics are in **one** `@njit` function (`sound.kernel.render`).
- `f = 440 * 2**((note-69)/12) * 8 / footage`; missing/invalid footage = 8'; footage via `organizer.models.voice_types.footage_value` (a `Fraction`) - the `sound` package must not import `organizer` (one-way dependency; the service passes `Fraction`s/strings).
- Starter models: sine=flute, saw=principal, triangle=string, square=reed, mixture = sum of sine partials (unison, octave, fifth).
- Engine on by default; disable via checkbox in new "Engine" tab; settings: audio device, buffer size, sample rate, max polyphony (+ master volume), persisted app-wide in `sound-engine.json` beside `midi-backend.json`.
- Progress dialog while the engine starts; use the frameless `BaseDialog` family (no `QMessageBox`/`QInputDialog`; `tests/test_dialogs.py` scans source). No hardcoded colors.
- Hauptwerk path unchanged; the engine plays alongside it. The tap must never block the MIDI threads.
- Follow CLAUDE.md patterns: facades stay thin, mixins for panels, tests use fakes (no audio hardware, no real second process in unit tests).
- Run tests with `python -m pytest`.

## Review Focus

- Audio device missing or unplugged at start: app must keep working, dialog shows the error, no hang.
- Profile load/create replaces all voices and keyboards: mirror is fully re-synced and no pipe keeps sounding.
- Note Off arriving for a note never seen (or twice), Note On velocity 0: no stuck or negative state.
- Extreme registers: 32' on note 0 and 1/2' on note 127 (silent, no NaN/inf, no aliasing crash).
- Sound process dies or the user toggles the checkbox repeatedly: no orphan process, no stuck dialog, clean restart.

---

## File Structure

- `sound/__init__.py`, `sound/frequency.py` - pitch formula.
- `sound/pipes.py` - `VirtualPipe` + five models + `PIPE_CLASSES`.
- `sound/voice.py` - mirror `Voice` (`make_pipes`, lazy cache).
- `sound/kernel.py` - the single `render` njit function.
- `sound/mixer.py` - slot arrays, table pool, polyphony/stealing, calls the kernel.
- `sound/protocol.py` - picklable message dataclasses.
- `sound/core.py` - `SoundEngineCore`: registry, drawn-state, held keys, message handling; no audio/process.
- `sound/settings.py` - `SoundSettings` + JSON store.
- `sound/process.py` - audio backends, `run_sound_process`, startup stages.
- `midi/driver.py`, `midi/communication_driver.py` - note tap.
- `organizer/services/sound_service.py` - Qt facade.
- `organizer/ui/panels/engine_panel.py`, `organizer/ui/dialogs/engine_startup_dialog.py`; edits to `render_scope.py`, `main_window.py`.
- Tests: `tests/sound/` (new dir, `__init__.py` if the repo's tests use packages) plus `tests/test_sound_service.py`, `tests/test_engine_panel.py`, `tests/test_driver_tap.py`.

---

### Task 1: Dependencies and pitch formula

**Files:**
- Modify: `requirements.txt` (add `numpy`, `numba`, `sounddevice`)
- Create: `sound/__init__.py`, `sound/frequency.py`
- Test: `tests/sound/test_frequency.py`

**Interfaces:**
- Produces: `pipe_frequency(note: int, footage: Fraction | None) -> float`; `DEFAULT_FOOTAGE = Fraction(8)`.

- [ ] **Step 1: Write failing tests** `test_frequency.py`: `pipe_frequency(69, Fraction(8)) == pytest.approx(440.0)`; `(69, Fraction(4))==880`; `(69, Fraction(2))==1760`; `(69, Fraction(16))==220`; `(69, Fraction(8,3)*...)` i.e. `Fraction(8,3)` (2 2/3') gives `440*3`; `(60, None) == pipe_frequency(60, Fraction(8))`; `(69, Fraction(0))` falls back to 8' (440).
- [ ] **Step 2: Run** `python -m pytest tests/sound/test_frequency.py -v`; expect FAIL (import error).
- [ ] **Step 3: Implement** `pipe_frequency` in `sound/frequency.py`; non-positive or `None` footage uses `DEFAULT_FOOTAGE`. Add the three requirements and `pip install -r requirements.txt`.
- [ ] **Step 4: Run tests**; expect PASS.
- [ ] **Step 5: Commit** `feat: sound package pitch formula and dependencies`.

### Task 2: Pipe models

**Files:**
- Create: `sound/pipes.py`
- Test: `tests/sound/test_pipes.py`

**Interfaces:**
- Consumes: `pipe_frequency`.
- Produces: `TABLE_SIZE = 2048`; `class VirtualPipe` with `__init__(self, note: int, footage: Fraction | None, sample_rate: int, params: dict | None = None)`, attributes `note`, `frequency: float`, `sample_rate`, `params: dict`, `audible: bool` (False when `frequency >= 0.45 * sample_rate`), and `make_sound(self) -> np.ndarray` (float32, length `TABLE_SIZE`, exactly one period, peak <= 1.0, empty array when not audible). Subclasses `FlueFlutePipe` (sine), `FluePrincipalPipe` (saw), `FlueStringPipe` (triangle), `ReedPipe` (square), `MixturePipe` (partials 1,2,3 with amplitudes from `params["partials"]`, default `[1.0, 0.6, 0.4]`). `PIPE_CLASSES: dict[str, type[VirtualPipe]]` keyed by `VoiceType.value` strings (`"flute"`, `"string"`, `"principal"`, `"mixture"`, `"reed"`). Saw/square/triangle are built additively with only partials below Nyquist (band-limited).

- [ ] **Step 1: Write failing tests**: for each class at note 69/8': dtype float32, length 2048, all finite, `abs().max() <= 1.0`, dominant FFT bin is bin 1 (one period); saw has partial 2 amplitude ~ half of partial 1; square has no even partials (bin 2 < 1% of bin 1); `MixturePipe` has energy at bins 1, 2 and 3; `FluePrincipalPipe(127, Fraction(1,2), 48000)` is not audible and returns an empty float32 array; `FluePrincipalPipe(0, Fraction(32), 48000)` is finite; high saw (note 100, 8') has no energy above Nyquist-folded bins (compare against a naive saw: band-limited table has zero amplitude at bins above `floor(0.5*48000/f)`); every `VoiceType` value is a key of `PIPE_CLASSES`.
- [ ] **Step 2: Run**; expect FAIL.
- [ ] **Step 3: Implement** the classes; one shared helper builds an additive table from `(harmonic -> amplitude)` using numpy; normalize to peak 0.9.
- [ ] **Step 4: Run**; expect PASS.
- [ ] **Step 5: Commit** `feat: virtual pipe models`.

### Task 3: Mirror voice

**Files:**
- Create: `sound/voice.py`
- Test: `tests/sound/test_voice.py`

**Interfaces:**
- Consumes: `PIPE_CLASSES`, `VirtualPipe`.
- Produces: `class Voice` with `__init__(self, voice_id: int, name: str, voice_type: str, footage: Fraction | None, sample_rate: int, base_note: int = 60)`; `base_pipe: VirtualPipe`; `make_pipes(self, notes: range = range(0, 128)) -> dict[int, VirtualPipe]` (derives pipes from the base pipe's class and params by the frequency formula); `pipe(self, note: int) -> VirtualPipe` (lazy, cached); `update(self, name=..., voice_type=..., footage=...)` clears the cache; `set_sample_rate(rate)` clears the cache. Unknown `voice_type` falls back to `FluePrincipalPipe`.

- [ ] **Step 1: Write failing tests**: pipe for note 60 at 8' has `frequency` ~261.63 and at 4' ~523.25; `make_pipes()` has 128 entries with matching `note`; `pipe(60) is pipe(60)` (cached) and a new object after `update(footage=Fraction(4))`; `Voice(..., "mixture", ...)` yields `MixturePipe`; unknown type does not raise.
- [ ] **Step 2: Run**; expect FAIL.
- [ ] **Step 3: Implement** `Voice`.
- [ ] **Step 4: Run**; expect PASS.
- [ ] **Step 5: Commit** `feat: sound voice with derived pipes`.

### Task 4: Kernel and mixer with polyphony

**Files:**
- Create: `sound/kernel.py`, `sound/mixer.py`
- Test: `tests/sound/test_kernel.py`, `tests/sound/test_mixer.py`

**Interfaces:**
- Produces: `render(out: np.ndarray, pool: np.ndarray, state: np.ndarray, phase: np.ndarray, inc: np.ndarray, gain: np.ndarray, env: np.ndarray, tbl_off: np.ndarray, attack_step: float, release_step: float, master: float) -> None` decorated `@njit(cache=True, fastmath=True)`: `out` float32 (zeroed then filled); per slot `state` int8 (0 free, 1 attack/sustain, 2 releasing), `phase` float64 in [0,1), `inc` float64 cycles/sample, `gain`/`env` float32, `tbl_off` int64 into `pool` (length `TABLE_SIZE` each); linear-interpolated table read; envelope ramps by steps and frees a slot when releasing env reaches 0; output through a soft limiter (`tanh`-style) scaled by `master`.
- `class Mixer`: `__init__(self, sample_rate: int, max_polyphony: int, attack_ms: float = 8.0, release_ms: float = 60.0)`; `note_on(self, key: Hashable, pipe: VirtualPipe, gain: float = 0.15) -> None` (key identifies the sounding pipe, e.g. `(keyboard_id, voice_id, note)`; audible-less pipes ignored; table copied into the pool once per distinct pipe object); `note_off(self, key) -> None` (start release, ignore unknown key); `release_all(self) -> None`; `process(self, frames: int) -> np.ndarray` (float32, calls `render`); `set_master(float)`; property `active_count: int`; `set_max_polyphony(n)`. Stealing at the limit: oldest releasing slot, else oldest sounding slot (fast ramp-out); never raises.

- [ ] **Step 1: Write failing tests**: kernel - a single slot of a sine table at 440 Hz / 48000 renders float32, dominant FFT bin at 440 Hz (±1 bin), no NaN; releasing slot is freed after `release_ms` worth of samples (state 0); two slots sum (amplitude larger than one); output magnitude stays <= 1.0 with 200 slots. Mixer - `note_on` then `process(512)` gives non-zero audio and `active_count == 1`; `note_off` for unknown key is a no-op; double `note_on` with same key does not leak slots; at `max_polyphony=4`, 6 `note_on`s keep `active_count <= 4` and the newest is sounding; releasing slots are stolen before sounding ones; no sample-to-sample jump larger than 0.5 at attack start and at stealing (click check); inaudible pipe adds no slot.
- [ ] **Step 2: Run**; expect FAIL.
- [ ] **Step 3: Implement** the kernel (compile on first call) and `Mixer` (preallocated arrays; `pool` grows geometrically; keep a `key -> slot` dict).
- [ ] **Step 4: Run**; expect PASS.
- [ ] **Step 5: Commit** `feat: numba mixing kernel with polyphony`.

### Task 5: Protocol and engine core

**Files:**
- Create: `sound/protocol.py`, `sound/core.py`
- Test: `tests/sound/test_core.py`

**Interfaces:**
- Produces (protocol, frozen picklable dataclasses): `VoiceAdded(voice_id: int, name: str, voice_type: str, footage: str | None)`, `VoiceChanged(same fields)`, `VoiceRemoved(voice_id: int)`, `KeyboardsChanged(keyboards: tuple[tuple[str, int, tuple[int, ...]], ...])` (keyboard_id, logical channel, voice_ids), `DrawnState(drawn_voice_ids: frozenset[int])`, `NoteEvent(channel: int, note: int, on: bool)`, `SettingsChanged(sample_rate: int, max_polyphony: int, master_volume: float)`, `Shutdown()`, `FullSync(voices: tuple[VoiceAdded, ...], keyboards: KeyboardsChanged, drawn: DrawnState)`; engine->app: `Stage(name: str, fraction: float)`, `Ready()`, `Failed(error: str)`, `Stats(active_pipes: int, underruns: int)`.
- `class SoundEngineCore`: `__init__(self, mixer_factory: Callable[[int, int], Mixer])`; `handle(self, message) -> None` for all app->engine messages; `process(frames) -> np.ndarray`. Footage strings are parsed with `fractions.Fraction` of `" ".join` parts (e.g. `"2 2/3"` -> 8/3; invalid -> None). Behavior: a note sounds pipes for every voice in the keyboard's `voice_ids` that is drawn, keyed `(keyboard_id, voice_id, note)`; the core keeps a held-notes table per channel; `DrawnState`/`VoiceChanged`/`KeyboardsChanged` diff against what is sounding: newly drawn voices start for held keys, undrawn voices are released, a keyboard whose channel or voice list changed releases its pipes and restarts held keys on valid ones; `VoiceRemoved` releases; `FullSync` replaces everything and releases all first; Note Off for unknown notes is ignored; unknown channels ignored.

- [ ] **Step 1: Write failing tests** (with a recording fake mixer): note on with two drawn voices starts two pipes with frequencies from footage (8' and 2 2/3' at note 60: ratio 3); undrawn voice not started; drawing a voice while key held starts it; undrawing releases it; note off releases all; duplicate/unknown note off no-ops; `VoiceChanged(footage="4")` for a sounding voice releases and restarts at new pitch; channel change releases; `FullSync` releases all and rebuilds; removing a voice releases and drops it; invalid footage string plays as 8'.
- [ ] **Step 2: Run**; expect FAIL.
- [ ] **Step 3: Implement** protocol and core.
- [ ] **Step 4: Run**; expect PASS.
- [ ] **Step 5: Commit** `feat: sound protocol and engine core`.

### Task 6: Settings store

**Files:**
- Create: `sound/settings.py`
- Test: `tests/sound/test_settings.py`

**Interfaces:**
- Produces: `@dataclass SoundSettings(enabled: bool = True, device: str | None = None, buffer_size: int = 512, sample_rate: int = 48000, max_polyphony: int = 256, master_volume: float = 0.8)`; `SoundSettingsStore(path: Path)` with `load() -> SoundSettings` (missing/corrupt file or out-of-range values give defaults/clamped values: buffer 64-4096, rate in {44100, 48000, 96000}, polyphony 8-1024, volume 0-1) and `save(settings) -> None`; `default_settings_path() -> Path` next to `midi-backend.json` (find how that path is computed and reuse it).

- [ ] **Step 1: Write failing tests**: defaults when missing; round trip; corrupt JSON gives defaults; clamping; unknown keys ignored.
- [ ] **Step 2: Run**; FAIL. **Step 3: Implement.** **Step 4: Run**; PASS.
- [ ] **Step 5: Commit** `feat: sound engine settings store`.

### Task 7: Sound process and audio backend

**Files:**
- Create: `sound/process.py`
- Test: `tests/sound/test_process.py`

**Interfaces:**
- Consumes: `SoundEngineCore`, `Mixer`, protocol.
- Produces: `class AudioBackend(Protocol)` with `open(device: str | None, sample_rate: int, buffer_size: int, callback: Callable[[int], np.ndarray]) -> None`, `close() -> None`, `list_devices() -> list[str]`; `SoundDeviceBackend` (sounddevice `OutputStream`, mono duplicated to stereo or device channels, float32, callback fills from `callback(frames)`); `FakeAudioBackend` lives in `tests/sound/fakes.py` (sound tests stay in their own `tests/sound/` folder with their own fakes and `conftest.py`, separate from the existing MIDI/UI tests; only Qt/driver-integration tests, Tasks 8-10, live in `tests/`) (records open args, can raise on open, lets tests pull buffers); `run_sound_process(inbox: Connection, outbox: Connection, settings: SoundSettings, backend_factory: Callable[[], AudioBackend] | None = None) -> None` - module-level, spawn-safe. Sequence: send `Stage("Starting sound process", 0.1)`, `Stage("Compiling synthesis kernel", 0.3)` (run `render` once on dummy buffers to trigger/cached-load), `Stage("Opening audio device", 0.8)`, open backend, send `Ready()`; on any exception send `Failed(str(exc))` and return. A reader thread moves inbox messages into a `queue.SimpleQueue`; the audio callback drains it (non-blocking) into `core.handle` then `core.process`. `Shutdown` closes the backend and returns. Sends `Stats` about once per second. Numba cache dir: set `NUMBA_CACHE_DIR` to `~/.organizer/numba-cache` (created) before importing `sound.kernel`. `SettingsChanged` with a new sample rate reopens the backend.

- [ ] **Step 1: Write failing tests** (run `run_sound_process` in a thread with `multiprocessing.Pipe` and `FakeAudioBackend`): stages arrive in order then `Ready`; backend open failure sends `Failed` with the message and the function returns; `NoteEvent` after `FullSync` produces non-zero audio from the fake backend's callback; `Shutdown` closes the backend and ends the thread; `SettingsChanged` with a new rate reopens.
- [ ] **Step 2: Run**; FAIL. **Step 3: Implement.** **Step 4: Run**; PASS.
- [ ] **Step 5: Commit** `feat: sound process with audio backend`.

### Task 8: Driver note tap

**Files:**
- Modify: `midi/driver.py` (add `add_virtual_note_listener(listener: Callable[[int, int, bool], None]) -> Callable[[], None]` returning a remover, plus a protected `_notify_virtual_note(message: list[int]) -> None`), `midi/communication_driver.py` (call `_notify_virtual_note` at the top of `_send_virtual_message`, before the `_virtual_output_available` check), and `MidiDriver._send_virtual_message` in `midi/driver.py` likewise.
- Test: `tests/test_driver_tap.py`

**Interfaces:**
- Produces: listener called as `listener(logical_channel: int, note: int, on: bool)` with `logical_channel` 1-16 for Note On/Off messages whose channel is not in the reserved set (12-15); Note On with velocity 0 is `on=False`; listener exceptions are logged, never raised; listeners must be cheap (document in `midi/README.md`).

- [ ] **Step 1: Write failing tests** with the existing fakes: a device note through `process_device_message` calls the listener with the device's logical channel and note; works when the virtual output is unavailable; messages on channels 12, 14, 15 and CC messages do not call it; velocity-0 Note On gives `on=False`; a coupled note (channel coupler) produces a call per target channel; the remover stops callbacks; a raising listener does not break sending.
- [ ] **Step 2: Run**; FAIL. **Step 3: Implement** (both drivers). **Step 4: Run** that file and the whole `tests/test_driver.py tests/test_communication_driver.py tests/test_engine_benchmark.py`; PASS.
- [ ] **Step 5: Commit** `feat: driver tap for keyboard notes`.

### Task 9: SoundService

**Files:**
- Create: `organizer/services/sound_service.py`
- Modify: `organizer/ui/main_window.py` (construct service, wire signals) - minimal here, UI in Task 10
- Test: `tests/test_sound_service.py`

**Interfaces:**
- Consumes: protocol, `SoundSettingsStore`, `run_sound_process`, `MidiService.driver.add_virtual_note_listener`, `OrganService.state`.
- Produces: `class SoundService(QObject)` with signals `status_changed(str)` (values "stopped", "starting", "running", "error"), `stage_changed(str, float)`, `error_occurred(str)`, `stats_changed(int, int)`; constructor `SoundService(organ_service, midi_service, settings_store, process_factory=None)` (`process_factory` lets tests inject an in-process fake channel); `settings -> SoundSettings`; `apply_settings(settings: SoundSettings) -> None` (persists; enable/disable starts/stops the process; other changes sent as `SettingsChanged`, or restart for device/buffer changes); `start()` (called at startup when enabled), `stop()`, `shutdown()`; `sync_registry() -> None` builds and sends `FullSync` from `OrganService.state` (voices with `voice_id`, `name`, `voice_type.value`, `footage`; keyboards `object_id`, `channel`, `voice_ids or []`; drawn = ids with `voice.is_enabled`); `sync_drawn() -> None` sends `DrawnState` only if changed; a Qt timer (30 ms, reuse the polling pattern) reads the engine outbox for `Stage/Ready/Failed/Stats` messages. Notes: the tap listener maps nothing - it forwards `NoteEvent(channel, note, on)` directly (the core resolves channel -> keyboard) via a non-blocking send; if the process is not running it drops the event. A dead process (`is_alive()` False) while "running" -> status "error" and `error_occurred`.

- [ ] **Step 1: Write failing tests** (fake process/channel): enabled settings start the process and `status_changed("starting")` then "running" on `Ready`; `Failed` gives "error" and emits `error_occurred`; `sync_registry` sends one `FullSync` with correct footage strings and drawn ids; `sync_drawn` twice with no change sends one message; tap note events are forwarded as `NoteEvent` and dropped when stopped; disabling stops the process and sends `Shutdown`; `shutdown()` is idempotent; a process that dies flips status to "error".
- [ ] **Step 2: Run**; FAIL.
- [ ] **Step 3: Implement** `SoundService`; call `sync_registry()` on `Ready` and on profile load/structure changes, `sync_drawn()` from the point where applied voice state changes (find the single place through which `apply_midi_change`, silent updates, combinations and Crescendo funnel - e.g. the window's `_refresh`/`_refresh_non_ui` - and hook there rather than in each manager).
- [ ] **Step 4: Run** the new tests plus `tests/test_organ_service.py tests/test_midi_service.py`; PASS.
- [ ] **Step 5: Commit** `feat: sound service`.

### Task 10: Engine tab and startup dialog

**Files:**
- Create: `organizer/ui/panels/engine_panel.py` (`EnginePanel` mixin), `organizer/ui/dialogs/engine_startup_dialog.py` (`EngineStartupDialog(BaseDialog)`)
- Modify: `organizer/ui/render_scope.py` (`Panel.ENGINE`, `PANEL_TAB_KEYS["Engine"]`), `organizer/ui/main_window.py` (mixin, `_add_panel_tab("Engine", ...)`, show dialog on `status_changed("starting")`, close on running/error), `tests/test_refresh_scopes.py` if it enumerates panels.
- Test: `tests/test_engine_panel.py`

**Interfaces:**
- Consumes: `SoundService` signals and `apply_settings`.
- Produces: tab widgets with object names `engine-enabled` (checkbox), `engine-device` (combo; "Default" + `list_devices()`), `engine-buffer`, `engine-rate`, `engine-polyphony`, `engine-volume`, `engine-status` (label), `engine-stats` (label); changes call `apply_settings`. `EngineStartupDialog.set_stage(text: str, fraction: float)` (indeterminate until the first stage), `show_error(text: str)` (shows a close button, no spinner). The dialog is non-blocking for the event loop (modeless or `open()`), never auto-reopens after a user closes it for the same start.

- [ ] **Step 1: Write failing tests** (offscreen, `tests/qt_support.py`, dispose windows with the shared helper): checkbox is checked by default; unchecking calls `apply_settings(enabled=False)`; combo/spinners reflect loaded settings; `status_changed("starting")` shows the dialog and `stage_changed` updates its text and bar; "running" closes it; "error" shows the error text and keeps it open until closed; status label updates; tab title "Engine" exists; `tests/test_dialogs.py` still passes (no forbidden widgets).
- [ ] **Step 2: Run**; FAIL. **Step 3: Implement** (theme-aware, follow an existing panel for layout/QSS). **Step 4: Run** new tests plus `tests/test_dialogs.py tests/test_main_window_smoke.py tests/test_refresh_scopes.py tests/test_render_scope.py`; PASS.
- [ ] **Step 5: Commit** `feat: Engine tab and startup progress dialog`.

### Task 11: End-to-end check and docs

**Files:**
- Modify: `README.md` (user-facing: Engine tab, requirements, audio device), `CLAUDE.md` (architecture paragraph on `sound/`, tap, service), `midi/README.md` (tap API)
- Test: `tests/sound/test_end_to_end.py`

- [ ] **Step 1: Write the test**: wire `SoundService` + `SoundEngineCore` + `Mixer` in-process through a fake channel with a real `OrganService` state (one keyboard, voices Principal 8' and Quinte 2 2/3'); drive a note through `MidiCommunicationDriver` fakes (device note -> tap -> service -> core); render a buffer and assert FFT peaks at the 8' and 2 2/3' frequencies; toggling a voice off removes its peak; creating a new voice in the model appears in the mirror after `sync_registry`.
- [ ] **Step 2: Run**; fix any wiring gaps found; expect PASS.
- [ ] **Step 3: Run everything**: `python -m pytest`; all pass.
- [ ] **Step 4: Manual check**: `python -m organizer.main`; confirm the progress dialog appears, the Engine tab opens, pressing a key on a connected keyboard sounds, unchecking the box silences it; report what was not verified.
- [ ] **Step 5: Commit** `docs: sound engine`.
