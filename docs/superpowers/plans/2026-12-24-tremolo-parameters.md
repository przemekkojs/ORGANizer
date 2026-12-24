# Tremolo Parameters Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Rate and depth sliders for every keyboard's Tremolo, heard while dragging.

**Architecture:** `Tremolo` gains `depth_cents` beside `rate_hz`; it travels in `KeyboardModulation` and `NativeMixer.set_modulation` turns it into the existing tremolo bus params. A small modeless dialog opened from the Registers Tremolo box edits both, like `SynthParamsDialog`.

**Tech Stack:** Python 3.11, PySide6, pytest. No Rust change (the engine already accepts 0..100 cents and 0.5..15 Hz).

**Spec:** `docs/superpowers/specs/2026-12-24-tremolo-and-midi-types-design.md`, Part 1.

## Global Constraints

- Rate: 0.5 to 15.0 Hz in steps of 0.1. Default 5.6.
- Depth: 1 to 100 cents, peak deviation in each direction. Default 10.
- Amplitude and tone follow depth: factor = `min(depth / 10, 2)` applied to `amp_depth` 0.18 and `tone_depth` 0.15.
- Stored values are optional and saved only when set; `ProfileStore.VERSION` is 9 (8 is taken by Fit). Projects 0a, 0b and stage 2 share this one number.
- `sound/expression.py` stays numpy-free; `sound/` never imports `organizer` or `midi`.
- The user manual is not touched.

## Review Focus

1. A sample-set rate outside the slider's 0.1 grid (4.33 Hz): opening the dialog shows it and does not rewrite it. (Task 3)
2. A profile is loaded or a keyboard removed while the dialog is open: the dialog closes; no write lands on another keyboard. (Task 3)
3. Reset after editing returns the sound to 10 cents, amp 0.18, tone 0.15, not to the last slider values. (Task 2)
4. A damaged profile value (`"depth_cents": "x"`, NaN, 500): loads as unset or clamped, never fails the load. (Task 1)
5. Engine mode off: no "Parameters..." item, and assignment on right-click still works. (Task 3)

---

### Task 1: Model, storage and service

**Files:**
- Modify: `organizer/models/organ_objects.py` (`TREMOLO_DEPTH_RANGE`, `Tremolo.depth_cents`, `to_dict` near line 445), `organizer/models/__init__.py`, `organizer/models/serialization.py` (`_read_tremolos`), `organizer/services/organ_components/tremolos.py`, `organizer/services/organ_service.py`, `organizer/services/profile_store.py`
- Test: `tests/test_unassigned_devices.py`, and every assertion of the current version 8 (`tests/test_profiles.py`, `tests/test_sample_ref.py`, `tests/test_engine_options.py`)

**Interfaces:**
- Produces: `TREMOLO_DEPTH_RANGE = (1.0, 100.0)`; `Tremolo.depth_cents: float | None = None`; `OrganService.set_tremolo_depth(keyboard_id: str, depth_cents: float | None) -> None` (raises `ValueError` outside the range, like `set_tremolo_rate`); saved key `"depth_cents"`.

- [ ] **Step 1: Write the failing test**

```python
def test_tremolo_depth_round_trip_and_clamp(tmp_path):
    organ = _service(tmp_path)
    organ.create_empty_profile("P")
    kb = organ.add_keyboard("K", "Manual", UNASSIGNED_DEVICE)
    organ.set_tremolo_depth(kb.object_id, 25)
    data = organ.state.to_dict()
    assert data["tremolos"][0]["depth_cents"] == 25.0
    for bad in (0, 101, True, math.nan):
        with pytest.raises(ValueError):
            organ.set_tremolo_depth(kb.object_id, bad)

    def load(depth):
        data["tremolos"][0]["depth_cents"] = depth
        return type(organ.state).from_dict(json.loads(json.dumps(data, allow_nan=True)))

    assert load(500).tremolos[kb.object_id].depth_cents == 100.0
    assert load(0).tremolos[kb.object_id].depth_cents == 1.0
    assert load("x").tremolos[kb.object_id].depth_cents is None
    assert load(math.nan).tremolos[kb.object_id].depth_cents is None
    organ.set_tremolo_depth(kb.object_id, None)
    assert "depth_cents" not in organ.state.to_dict()["tremolos"][0]


def test_tremolo_depth_survives_closing(tmp_path):
    organ = _service(tmp_path)
    organ.create_empty_profile("P")
    kb = organ.add_keyboard("K", "Manual", UNASSIGNED_DEVICE)
    organ.set_tremolo_depth(kb.object_id, 25)
    organ.flush()
    assert _service(tmp_path).state.tremolos[kb.object_id].depth_cents == 25.0
```

- [ ] **Step 2: Run** `python -m pytest tests/test_unassigned_devices.py -k tremolo -v`. Expected: FAIL, no `set_tremolo_depth`.
- [ ] **Step 3: Implement.** Both tremolo setters save with `save_profile_deferred()` (they are now slider edits); neither calls listeners. Add 9 to `SUPPORTED_VERSIONS`, set `VERSION = 9`, extend the comment, and change every assertion of the current version (8) to 9 (`grep -rn "version" tests`).
- [ ] **Step 4: Run** `python -m pytest tests/test_unassigned_devices.py tests/test_profiles.py tests/test_profile_golden.py tests/test_sample_ref.py tests/test_engine_options.py tests/test_instrument_builder.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat: store tremolo depth per keyboard`

### Task 2: Depth reaches the engine

**Files:**
- Modify: `sound/expression.py`, `sound/protocol.py` (`KeyboardModulation`), `sound/core.py` (`_apply_modulation`), `sound/native_mixer.py` (`set_modulation`), `organizer/services/sound_service.py` (`_modulation`), `tests/sound/fakes.py`
- Test: `tests/sound/test_native_mixer.py`, `tests/test_sound_service.py`

**Interfaces:**
- Consumes: `Tremolo.depth_cents`.
- Produces: `tremolo_depths(depth_cents: float | None) -> tuple[float, float, float]` (pitch cents, amp, tone) in `sound/expression.py`; `KeyboardModulation.tremolo_depth_cents: float | None = None`; `set_modulation(keyboard_id, swell, tremolo, tremolo_rate_hz=None, tremolo_depth_cents=None)`.

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("depth,expected", [
    (None, (10.0, 0.18, 0.15)),
    (5, (5.0, 0.09, 0.075)),
    (20, (20.0, 0.36, 0.30)),
    (100, (100.0, 0.36, 0.30)),
])
def test_tremolo_depth_sends_pitch_amp_and_tone(depth, expected):
    engine, mixer = make()
    start = len(engine.named("set_bus_param"))
    mixer.set_modulation("SW", None, True, tremolo_depth_cents=depth)
    sent = bus_params(engine.named("set_bus_param")[start:])
    assert [sent[(0, 6)], sent[(0, 7)], sent[(0, 8)]] == pytest.approx(list(expected))


def test_modulation_carries_the_keyboard_tremolo_depth(setup):
    setup.run()
    kb = setup.great.object_id
    setup.organ.set_tremolo_depth(kb, 30)
    setup.service.sync()
    assert wait_for(lambda: setup.process.messages(ModulationChanged))
    assert setup.process.messages(ModulationChanged)[-1] == ModulationChanged(
        (KeyboardModulation(kb, None, False, tremolo_depth_cents=30.0),))
```

In `test_set_modulation_sends_swell_and_tremolo_for_the_keyboard_bus` the expected list gains `(1, 6, 10.0), (1, 7, pytest.approx(0.18)), (1, 8, pytest.approx(0.15))`.

- [ ] **Step 2: Run** `python -m pytest tests/sound/test_native_mixer.py tests/test_sound_service.py -k "tremolo or modulation" -v`. Expected: FAIL.
- [ ] **Step 3: Implement.** `set_modulation` always sends all three values, so a Reset restores the defaults.
- [ ] **Step 4: Run** `python -m pytest tests/sound tests/test_sound_service.py -q`. Expected: PASS (native tests skip without a build).
- [ ] **Step 5: Commit** `feat: send tremolo depth to the sound engine`

### Task 3: Menu and dialog

**Files:**
- Create: `organizer/ui/dialogs/tremolo_params_dialog.py`, `tests/test_tremolo_params_dialog.py`
- Modify: `organizer/ui/panels/voices_panel.py` (`_accessoires_section`, new `_tremolo_menu_actions`, `_tremolo_menu`, `_open_tremolo_params`, `_close_stale_tremolo_dialogs`), `organizer/ui/main_window.py` (dictionary beside `_synth_dialogs`; call beside `_close_stale_synth_dialogs`)
- Test: `tests/test_voices_panel.py`

**Interfaces:**
- Consumes: `set_tremolo_rate`, `set_tremolo_depth`, `SoundService.sync_modulation()`.
- Produces: `TremoloParamsDialog(keyboard, organ_service, sound_service, parent=None)`, a modeless `BaseDialog` titled `Tremolo: <keyboard name>` with `QSlider#tremolo-rate` (5..150, tenths of Hz), `QSlider#tremolo-depth` (1..100), value labels `"5.6 Hz"` / `"10 ct"`, button `QPushButton#tremolo-reset`, and "Close". `_tremolo_menu_actions(keyboard_id: str) -> list[str]`.

- [ ] **Step 1: Write the failing tests** (fixture as in `tests/test_synth_params_dialog.py`; `sync_modulation` replaced by a recorder `sends`)

```python
def test_menu_offers_parameters_only_with_the_built_in_engine(env):
    window, organ, kb, _sends = env
    for mode, expected in (("off", ["Assign MIDI..."]),
                           ("synth", ["Assign MIDI...", "Parameters..."]),
                           ("sampler", ["Assign MIDI...", "Parameters..."])):
        organ.state.engine_mode = mode
        assert window._tremolo_menu_actions(kb.object_id) == expected


def test_dialog_shows_defaults_without_storing_them(env):
    window, organ, kb, sends = env
    dialog = TremoloParamsDialog(kb, organ, window.sound_service, window)
    assert dialog.findChild(QSlider, "tremolo-rate").value() == 56
    assert dialog.findChild(QSlider, "tremolo-depth").value() == 10
    tremolo = organ.state.tremolos[kb.object_id]
    assert (tremolo.rate_hz, tremolo.depth_cents, sends) == (None, None, [])


def test_an_imported_rate_off_the_grid_is_not_rewritten(env):
    window, organ, kb, _sends = env
    organ.set_tremolo_rate(kb.object_id, 4.33)
    TremoloParamsDialog(kb, organ, window.sound_service, window)
    assert organ.state.tremolos[kb.object_id].rate_hz == 4.33


def test_sliders_store_only_what_was_touched_and_reset_clears_both(env):
    window, organ, kb, sends = env
    dialog = TremoloParamsDialog(kb, organ, window.sound_service, window)
    dialog.findChild(QSlider, "tremolo-depth").setValue(40)
    tremolo = organ.state.tremolos[kb.object_id]
    assert (tremolo.rate_hz, tremolo.depth_cents) == (None, 40.0)
    dialog.findChild(QSlider, "tremolo-rate").setValue(70)
    assert tremolo.rate_hz == 7.0
    dialog.findChild(QPushButton, "tremolo-reset").click()
    assert (tremolo.rate_hz, tremolo.depth_cents) == (None, None)
    assert dialog.findChild(QSlider, "tremolo-rate").value() == 56
    assert len(sends) == 3


def test_dialog_closes_when_its_keyboard_is_removed(env):
    window, organ, kb, _sends = env
    organ.state.engine_mode = "synth"
    window._open_tremolo_params(kb.object_id)
    organ.remove_keyboard(kb.object_id)
    window._close_stale_tremolo_dialogs()
    assert window._tremolo_dialogs == {}
```

Change `test_tremolo_toggle_is_midi_assignable`: it replaces `window._tremolo_menu` and asserts the right click calls it with the keyboard id (engine mode does not matter to it), and that `_tremolo_menu_actions` contains "Assign MIDI...".

- [ ] **Step 2: Run** `python -m pytest tests/test_tremolo_params_dialog.py tests/test_voices_panel.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.** The right-click menu is a `QMenu#tremolo-menu` like `_voice_menu`. Keep the tooltip or property `_make_midi_assignable` sets for tests if any; set the context-menu policy here. Sliders load with signals blocked. A stale dialog is one whose `state.tremolos.get(keyboard_id)` is not the object it opened on. Sliders are plain `QSlider` (as in `SynthParamsDialog`; `SafeSlider` resets to 0 on double click).
- [ ] **Step 4: Run** `python -m pytest tests/test_tremolo_params_dialog.py tests/test_voices_panel.py tests/test_dialogs.py tests/test_safe_inputs.py tests/test_refresh_scopes.py -q`. Expected: PASS.
- [ ] **Step 5: Run** `python -m pytest -q`. Expected: PASS.
- [ ] **Step 6: Commit** `feat: edit tremolo rate and depth in Registers`
