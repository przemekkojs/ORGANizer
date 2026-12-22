# Spatial Placement and Pedal Boost Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The instrument gets width (C / C# sides), depth and height per keyboard, and an audible pedal.

**Architecture:** Pan is computed per pipe in `sound/core.py` from a numpy-free `sound/spatial.py` and can be changed on a sounding handle. Each keyboard's bus in Rust gets two shelves, a delay line and a reverb send. The app stores a width per voice and three positions per keyboard and syncs them like modulation.

**Tech Stack:** Rust (PyO3) `native/organ_engine`, Python 3.11+, PySide6, pytest.

**Spec:** `docs/specs/2026-12-22-spatial-panorama-design.md`

## Global Constraints

- Pan scale -100..100 by MIDI note: `m = max(1, (96 - note) // 2 + 1)` up to 96, 1 above; even notes left, odd notes right.
- Width `w` -100..100: `w >= 0`: `m + 70 * w / 100`; `w < 0`: `m * (1 + w / 100)`. `pan = clamp(side * m' + offset, -100, 100) / 100`.
- Balance law with power compensation `sqrt(2 / (L^2 + R^2))`.
- Offsets -35 / 0 / +35; shelves at 200 Hz (low) and 4 kHz (high); delay line up to 20 ms.
- Height (gain / low / high / delay): bottom 0 / +1 / -1.5 dB / 0 ms; middle 0 / 0 / 0 / 1.5; top -0.5 / 0 / +1.5 / 3.
- Depth (gain / high / delay / send): near +1.5 / +1.5 dB / 0 ms / 0.7; middle 0 / 0 / 4 / 1.0; far -2.5 / -4 / 8 / 1.5.
- Pedal keyboard: extra +4 dB gain and +4 dB low shelf. Height and depth add (dB, ms); send is depth only.
- Defaults: center, middle, middle; a Pedal keyboard's height defaults to bottom.
- No clicks, no restarted notes, no allocation on the audio thread; `sound/spatial.py` stays numpy-free.
- `API_VERSION` / `REQUIRED_API_VERSION` 7 -> 8; `ProfileStore.VERSION` 6 -> 7.
- UI text in English.
- Known failures, also on `main`: `tests/test_engine_benchmark.py::test_no_loss_at_1000_msgs_per_second_mixed`, `::test_keyboard_path_p99_under_2ms`.

## Review Focus

1. One voice on two keyboards with different positions, both held: a width change gives each its own pan. Task 4.
2. Renaming a keyboard or changing its device keeps its positions. Task 5.
3. A hand-edited profile (`"width": 500`, `"position_depth": "behind"`) loads, with the value clamped or defaulted. Task 5.
4. A new sample rate or an engine restart keeps placement and width. Tasks 4 and 6.
5. Dragging the width slider on a held chord retargets a running pan ramp without a jump. Task 1.

---

### Task 1: Engine pan law and live pan

**Files:**
- Modify: `native/organ_engine/src/{engine,voices,command,py}.rs`, `sound/native.py`
- Test: `native/organ_engine/tests/` (new `pan.rs`), `tests/sound/test_native_engine.py`

**Interfaces:**
- Produces: `Engine::set_pan(&self, handle: u64, pan: f32)`; Python `Engine.set_pan(handle: int, pan: float)` (non-finite raises `ValueError`, unknown handle is ignored).
- Produces: `API_VERSION = 8`, `REQUIRED_API_VERSION = 8`.

- [ ] **Step 1: Write the failing tests** (build the engine and source as the neighbouring tests do; steady mono table)
  - `centred_pan_is_unchanged`: pan 0 gives L == R == the level before this change.
  - `panned_voice_keeps_power`: for pan in {0.3, 0.7, 1.0}, `rms_l² + rms_r²` equals the pan-0 value within 0.1 %; at 1.0, L is 0 and R is sqrt(2) times the pan-0 R.
  - `set_pan_ramps`: after `set_pan(h, -1.0)`, no sample-to-sample gain step exceeds `2 * gain / frames(20 ms)`; after 25 ms R is 0.
  - `set_pan_retargets_mid_ramp`: a second `set_pan` after 10 ms continues from the current gains (same step bound) and ends at the second target.
  - `set_pan_unknown_handle_is_ignored`: no rejected count, output unchanged.
  - Python: `set_pan` exists, `float("nan")` raises `ValueError`.
- [ ] **Step 2: Run** `cargo test --manifest-path native/organ_engine/Cargo.toml --test pan`. Expected: FAIL (no `set_pan`).
- [ ] **Step 3: Implement.** One `pan_gains(gain, pan) -> (f32, f32)` used by `start` and `Command::SetPan`; the slot keeps its base gain and a per-sample ramp over `PAN_RAMP_MS = 20.0`, applied in `render_slot` together with the envelope. Add the Python method and bump both versions. Update any existing test that asserted the old balance levels.
- [ ] **Step 4: Run** `cargo test --manifest-path native/organ_engine/Cargo.toml`, `python tools/build_engine.py`, `python -m pytest tests/sound/test_native_engine.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(engine): power-compensated pan that can move on a sounding pipe`

### Task 2: Bus shelves, delay and reverb send

**Files:**
- Create: `native/organ_engine/src/shelf.rs`, `native/organ_engine/src/delay.rs`
- Modify: `native/organ_engine/src/{bus,engine,lib,py}.rs`
- Test: unit tests in the new modules and `bus.rs`; `native/organ_engine/tests/no_alloc.rs`; a send test beside the existing engine reverb tests

**Interfaces:**
- Produces: `BusParam::LowShelf = 9` (dB, -24..24), `HighShelf = 10` (dB, -24..24), `Delay = 11` (ms, 0..20), `Send = 12` (linear, 0..2, default 1).
- Produces: Python constants `BUS_LOW_SHELF`, `BUS_HIGH_SHELF`, `BUS_DELAY`, `BUS_SEND`.

- [ ] **Step 1: Write the failing tests**
  - `flat_shelves_are_bit_exact`: 0 dB leaves the signal unchanged.
  - `low_shelf_lifts_bass_only`: +8 dB gives 8 ±0.5 dB at 40 Hz and 0 ±0.5 dB at 4 kHz.
  - `high_shelf_cuts_treble_only`: -4 dB gives -4 ±0.5 dB at 16 kHz and 0 ±0.5 dB at 200 Hz.
  - `delay_shifts_by_ms`: 8 ms at 48000 moves an impulse (after the change has settled) by 384 frames.
  - `delay_change_crossfades`: changing 0 -> 8 ms under a 100 Hz sine never steps more than twice the sine's own largest step.
  - `delay_drains_after_silence`: the delayed tail still comes out after the bus input turns silent.
  - `send_scales_only_the_reverb`: with a unit-impulse reverb, send 0 removes the wet signal, send 1.5 scales it by 1.5, the dry part is unchanged.
  - `no_alloc.rs`: a block with all four parameters changing allocates nothing.
- [ ] **Step 2: Run** `cargo test --manifest-path native/organ_engine/Cargo.toml`. Expected: FAIL.
- [ ] **Step 3: Implement.** RBJ cookbook shelves (slope 1) at `LOW_SHELF_HZ = 200.0` and `HIGH_SHELF_HZ = 4000.0`, dB smoothed like the swell, skipped entirely at 0 dB. Delay: a stereo ring of 8192 frames allocated in `Bus::new` (enough for 20 ms at 192 kHz), 20 ms cross-fade between taps, a change during a fade waits for its end. Order in `Bus::process`: tremolo, swell, shelves, gain, delay. The renderer keeps a preallocated stereo send buffer (each bus adds its output times its smoothed send) and convolves that instead of the bus sum; the dry path is unchanged.
- [ ] **Step 4: Run** the cargo tests, `python tools/build_engine.py`, `python -m pytest tests/sound -q`, then `$env:ORGANIZER_PERF=1; python -m pytest tests/sound/test_engine_perf.py -s`. Expected: PASS, within the budget.
- [ ] **Step 5: Commit** `feat(engine): shelves, delay and reverb send per bus`

### Task 3: `sound/spatial.py`

**Files:**
- Create: `sound/spatial.py`
- Test: `tests/sound/test_spatial.py`

**Interfaces:**
- Produces:
  - `LEFT_RIGHT = ("left", "center", "right")`, `HEIGHTS = ("bottom", "middle", "top")`, `DEPTHS = ("near", "middle", "far")`
  - `default_height(pedal: bool) -> str`
  - `@dataclass(frozen=True) Placement(lr="center", height="middle", depth="middle", pedal=False)`
  - `@dataclass(frozen=True) BusCues(gain: float, low_db: float, high_db: float, delay_ms: float, send: float, pan_offset: float)`
  - `NEUTRAL_CUES = BusCues(1.0, 0.0, 0.0, 0.0, 1.0, 0.0)`
  - `bus_cues(placement: Placement) -> BusCues`
  - `pipe_pan(note: int, width: int, offset: float) -> float` (-1..1; `width` clamped to -100..100)

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("note, pan", [(96, -0.01), (95, 0.01), (94, -0.02), (93, 0.02), (36, -0.31), (100, -0.01)])
def test_default_spread(note, pan):
    assert pipe_pan(note, 0, 0.0) == pytest.approx(pan)

def test_width_and_offset():
    assert pipe_pan(36, 100, 0.0) == -1.0                      # 31 + 70, clamped
    assert pipe_pan(96, 100, 0.0) == pytest.approx(-0.71)
    assert pipe_pan(36, -50, 0.0) == pytest.approx(-0.155)
    assert pipe_pan(36, -100, 0.0) == 0.0
    assert pipe_pan(36, -100, 35.0) == pytest.approx(0.35)

def test_centred_manual_is_neutral_in_level_and_tone():
    c = bus_cues(Placement())
    assert (c.gain, c.low_db, c.high_db, c.delay_ms, c.send, c.pan_offset) == (1.0, 0.0, 0.0, 5.5, 1.0, 0.0)

def test_pedal_default():
    c = bus_cues(Placement(height="bottom", pedal=True))
    assert c.gain == pytest.approx(10 ** (4 / 20))
    assert (c.low_db, c.high_db, c.delay_ms) == (5.0, -1.5, 4.0)

def test_far_top_right():
    c = bus_cues(Placement("right", "top", "far"))
    assert c.gain == pytest.approx(10 ** (-3 / 20))
    assert (c.high_db, c.delay_ms, c.send, c.pan_offset) == (-2.5, 11.0, 1.5, 35.0)
```

- [ ] **Step 2: Run** `python -m pytest tests/sound/test_spatial.py -q`. Expected: FAIL (no module).
- [ ] **Step 3: Implement** the module with the tables of Global Constraints.
- [ ] **Step 4: Run** the same command. Expected: PASS.
- [ ] **Step 5: Commit** `feat(sound): pipe spread and keyboard placement values`

### Task 4: Protocol, core and mixer

**Files:**
- Modify: `sound/protocol.py`, `sound/core.py`, `sound/native_mixer.py`, `sound/synth/pipe.py`, `sound/synth/voicing.py`, `tests/sound/fakes.py`
- Test: `tests/sound/test_core.py`, `tests/sound/test_native_mixer.py`, `tests/sound/test_synth_pipe.py`

**Interfaces:**
- Consumes: Tasks 1-3.
- Produces: `VoiceAdded` / `VoiceChanged` get a last field `width: int = 0`; `KeyboardPlacement(keyboard_id: str, lr: str, height: str, depth: str, pedal: bool)`; `PlacementChanged(keyboards: tuple[KeyboardPlacement, ...])`; `FullSync.placement: PlacementChanged = PlacementChanged(())`.
- Produces: `NativeMixer.note_on(key, pipe, gain=DEFAULT_GAIN, pan: float = 0.0)` (engine pan = `layer.pan + pan`, clamped), `set_pan(key, pan: float)`, `set_placement(keyboard_id: str, cues: BusCues)`; `_reset_bus` also restores `NEUTRAL_CUES`.

- [ ] **Step 1: Write the failing tests** (use `RecordingMixer`; it records `pans[key]` and `("set_placement", keyboard_id, cues)`)
  - a note starts with `pipe_pan(note, width, offset)` of its voice and keyboard, in synth and sampler mode;
  - `VoiceChanged` with only a new width: the held key's pan changes, no `off` / `on` / `remove_sources`;
  - `PlacementChanged`: the bus gets `bus_cues(...)`, held keys of that keyboard are re-panned, nothing restarts;
  - one voice held on two keyboards (left and right): a width change gives each key its own offset;
  - `FullSync` carries width and placement before any note; `SettingsChanged` with a new sample rate and `TuningChanged` re-apply both on the new mixer;
  - `NativeMixer` (fake engine): `set_placement` sets `BUS_GAIN`, `BUS_LOW_SHELF`, `BUS_HIGH_SHELF`, `BUS_DELAY`, `BUS_SEND`; `release_bus` resets them; `set_pan` reaches every layer handle of a held key and none of a released one;
  - synth: `statics[L.S_PAN] == 0.0` for every note (replaces the `pan_spread` test).
- [ ] **Step 2: Run** `python -m pytest tests/sound -q`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement.** The core keeps `_width: dict[int, int]` and `_placement: dict[str, Placement]`, cleared by `FullSync`; a keyboard without an entry has `NEUTRAL_CUES`. `_voice_changed` must handle the width before its early returns. Remove `VoicingParams.pan_spread` and its values; in `pipe.py` keep the `u = rnd.uniform(0.0, 1.0)` draw so the later random values do not move.
- [ ] **Step 4: Run** `python -m pytest tests/sound -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(sound): pipes spread over C and C# sides, keyboards placed in space`

### Task 5: Model, persistence and service

**Files:**
- Modify: `organizer/models/organ_objects.py`, `organizer/services/organ_service.py`, `organizer/services/organ_components/{voices,keyboards}.py`, `organizer/services/profile_store.py`
- Test: create `tests/test_spatial_model.py`; update the version asserts in `tests/test_profiles.py`, `tests/test_engine_options.py`, `tests/test_sample_ref.py`

**Interfaces:**
- Consumes: `sound.spatial` (Task 3).
- Produces: `Voice.width: int = 0`; `OrganKeyboard.position_lr / position_height / position_depth: str | None = None` (None = default); `OrganKeyboard.placement() -> Placement`.
- Produces: `OrganService.set_voice_width(voice_id: int, width: int) -> None`; `set_keyboard_position(object_id: str, axis: str, value: str) -> None` with axis `"lr" | "height" | "depth"` (unknown axis or value raises `ValueError`; the default value is stored as `None`). Both use `save_deferred`.

- [ ] **Step 1: Write the failing tests**
  - width 0 and default positions add no keys to `to_dict()`; `set_voice_width(1, 250)` stores 100 and survives a reload;
  - a version 6 profile loads with width 0; its pedal has `placement().height == "bottom"`, a manual `"middle"`;
  - `set_keyboard_position(pedal, "height", "bottom")` stores `None`; `"middle"` on a pedal is saved and reloaded;
  - `"width": 500` loads as 100, `"width": "x"` as 0, `"position_depth": "behind"` as `None`;
  - renaming a keyboard and changing its device keep its positions;
  - a saved profile has version 7.
- [ ] **Step 2: Run** `python -m pytest tests/test_spatial_model.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** with the keys `"width"`, `"position_lr"`, `"position_height"`, `"position_depth"`; `SUPPORTED_VERSIONS` gains 7. Check every place that rebuilds a keyboard or voice field by field.
- [ ] **Step 4: Run** `python -m pytest -q -k "spatial or profile or engine_options or sample_ref or organ_service"`. Expected: PASS.
- [ ] **Step 5: Commit** `feat: voice width and keyboard positions in the profile`

### Task 6: SoundService sync

**Files:**
- Modify: `organizer/services/sound_service.py`
- Test: `tests/test_sound_service.py`

**Interfaces:**
- Consumes: Task 4 messages, Task 5 model.
- Produces: `SoundService.sync_placement() -> None`, called by `sync()`; `_voice_message` fills `width`; `FullSync` carries `placement`.

- [ ] **Step 1: Write the failing tests:** `FullSync` has widths and one `KeyboardPlacement` per keyboard (`pedal` true only for type Pedal); a width change sends one `VoiceChanged`; a position change sends one `PlacementChanged` and no `KeyboardsChanged`; an unchanged `sync()` sends nothing; after a stop and start the `FullSync` carries the current values.
- [ ] **Step 2: Run** `python -m pytest tests/test_sound_service.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** like `sync_modulation`, including the `_sent_placement` reset in `_teardown` and its update where `FullSync` is sent.
- [ ] **Step 4: Run** the same command. Expected: PASS.
- [ ] **Step 5: Commit** `feat: send width and placement to the sound engine`

### Task 7: UI and docs

**Files:**
- Modify: `organizer/ui/widgets/safe_inputs.py`, `organizer/ui/panels/{voices_panel,keyboards_panel}.py`, `organizer/ui/main_window.py` (widget registry reset), `organizer/styles/*.qss` if the slider needs it, `README.md`, `sound/README.md`, `CLAUDE.md`
- Test: `tests/test_voices_panel.py`, create `tests/test_keyboard_position_ui.py`, `tests/test_safe_inputs.py`, `tests/test_refresh_scopes.py`

**Interfaces:**
- Consumes: Task 5 setters, `SoundService.sync()`.
- Produces: `SafeSlider(QSlider)`; widgets `voice-width-<voice_id>`, `keyboard-position-lr`, `keyboard-position-height`, `keyboard-position-depth`.

- [ ] **Step 1: Write the failing tests**
  - each voice row has a slider -100..100 at the voice's width with its value shown; moving it sets the width, syncs the sound service and renders no panel;
  - two rows of a shared voice stay in step; double-click sets 0; a wheel event changes nothing;
  - each keyboard card has the three combos (labels "Left-right", "Height", "Depth"; items as in the spec, capitalised) showing the placement, a pedal at "Bottom"; choosing an item calls the setter.
- [ ] **Step 2: Run** the four test files. Expected: FAIL.
- [ ] **Step 3: Implement**, registering the sliders per voice like `_voice_toggles`.
- [ ] **Step 4: Run** `python -m pytest -q`. Expected: PASS except the known failures.
- [ ] **Step 5: Update docs** (user behaviour in `README.md`; protocol, bus and spread in `sound/README.md`; in `CLAUDE.md` also correct the engine `API_VERSION` to 8 and the profile version to 7).
- [ ] **Step 6: Commit** `feat(ui): width slider and keyboard position`
- [ ] **Step 7: Listen** (the person, not an agent): tutti before and after, on headphones and speakers; watch the limiter lamp.
