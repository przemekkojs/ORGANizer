# Fixed Pistons, General Coupler, Sostenuto and Random Voices Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add always-available playing aids (MP..TT/RT pistons, General Coupler, Random Voices, Sostenuto) and give the Console's small switches one colour.

**Architecture:** A piston is a computed `RegisterGeneral` that goes into the active-General slot. The General Coupler is a runtime flag that changes only `Coupler.sounds`. Sostenuto lives in the MIDI driver: a released key is replaced by a "held" press, so couplers, transposer and zones keep applying to it.

**Tech Stack:** Python 3.11+, PySide6, pytest; no new dependencies, no engine (Rust) change.

**Spec:** `docs/superpowers/specs/2026-12-28-pistons-sostenuto-design.md`

## Global Constraints

- Branch `feature/pistons-sostenuto`. Profile `VERSION` 14, `SUPPORTED_VERSIONS` 1..14.
- Labels, exactly: `MP`, `MF`, `F`, `FF`, `TT`, `RT`, `GC`, `RV`, `S`; combination buttons `S` `X` `R` `T` (Set, Cancel, Reset, Trigger) in that order.
- Tooltip of RV: `Random voices`.
- Pistons, GC, RV, Sostenuto are Console-only and never persisted as active state.
- A piston or GC never changes `Voice.enabled` / `Coupler.enabled`.
- Colours only through theme roles (`accent`), never literals.
- `midi/` stays Qt-free; `organizer/models/` stays Qt-free.
- The user manual is not touched. `CLAUDE.md` is updated in the task that changes what it describes.
- Tests run with `python -m pytest`; no real MIDI or sound processes.

## Review Focus

1. A pyramid coupler toggled off by hand (or by the host) while GC is on: the host must not receive Off, and Off must take effect when GC goes off (Task 4).
2. A confirming device that never mirrors a piston press: nothing changes after the 1 s timeout; an external press toggles it (Task 7).
3. A split input whose one key plays two keyboards, Sostenuto on one of them: only that keyboard holds (Task 9).
4. Panic with piston + GC + Sostenuto engaged: everything silent, all three off (Tasks 5, 10).
5. A narrow Console (900 px) with seven Generals-panel buttons and seven switch tiles: nothing cut off (Tasks 8, 10).

---

# Stage 1: colours

### Task 1: Accent colour for switches and menu-bar buttons

**Files:**
- Modify: `organizer/styles/components/chrome.qss` (roles `panic`, `rescan`), `organizer/styles/components/console.qss` (`#console-controller-toggle:checked`), `organizer/ui/widgets/console_toggle.py` (`GroupSwitchTile.fill_color` and docstring)
- Test: `tests/test_console_tab.py`

- [ ] **Step 1: Write the failing test** (use the file's existing window fixture style)

```python
def test_group_switch_tile_is_accent_when_checked(qt):
    tile = GroupSwitchTile("R")
    tile.set_checked(True)
    assert tile.fill_color().name() == current_theme_manager().color("accent").lower()

def test_menu_bar_buttons_use_accent():
    qss = (STYLES / "components" / "chrome.qss").read_text(encoding="utf-8")
    for role in ("panic", "rescan"):
        block = qss.split(f'QToolButton[role="{role}"] {{')[1].split("}")[0]
        assert "{{accent}}" in block and "{{error}}" not in block and "{{toggle_on}}" not in block
```

Adapt the colour comparison to what `manager.color` returns (the neighbouring tests show how).

- [ ] **Step 2:** `python -m pytest tests/test_console_tab.py -q` → the two new tests FAIL.
- [ ] **Step 3:** Replace `toggle_on`/`error` with `accent` in those places (hover rules too). Voice, coupler and tremolo tiles are untouched.
- [ ] **Step 4:** `python -m pytest tests/test_console_tab.py tests/test_cancelers_ui.py tests/test_concert_mode.py -q` → PASS.
- [ ] **Step 5:** Commit `feat: accent colour for Console switches and menu-bar buttons`.

### Task 2: S X R T combination buttons

**Files:**
- Modify: `organizer/ui/widgets/console_view.py` (`_console_build_combinations`, `COMB_BUTTON_WIDTH` use), `organizer/styles/components/console.qss` if needed
- Test: `tests/test_console_combinations.py`

**Interfaces:** object names stay `console-comb-set|cancel|reset|trigger`.

- [ ] **Step 1: Write the failing test** (and change the existing `set_button.text() == "Set"` assertion to `"S"`)

```python
def test_action_buttons_are_four_letter_squares(env):
    window, organ, midi = env
    buttons = [_button(window, f"console-comb-{n}") for n in ("set", "cancel", "reset", "trigger")]
    assert [b.text() for b in buttons] == ["S", "X", "R", "T"]
    assert [b.toolTip() for b in buttons] == ["Set", "Cancel", "Reset", "Trigger"]
    assert all(b.width() == b.height() for b in buttons)
    assert all(b.property("role") == "confirm" for b in buttons)
    xs = [_x(window, b) for b in buttons]
    assert xs == sorted(xs)
```

- [ ] **Step 2:** run it → FAIL.
- [ ] **Step 3:** Square side `COMB_ROW_HEIGHT`, centred in its column; the number field keeps width `bar_width`. Set `compact` (no side padding) and `role="confirm"`; the existing checkable rule makes S outlined when off and filled when armed. MIDI pulse wiring unchanged.
- [ ] **Step 4:** `python -m pytest tests/test_console_combinations.py tests/test_console_window.py -q` → PASS.
- [ ] **Step 5:** Commit `feat: one-letter combination buttons (S X R T)`.

---

# Stage 2: pistons, General Coupler, Random Voices

### Task 3: Manual hierarchy

**Files:**
- Modify: `organizer/models/organ_objects.py` (`OrganKeyboard.manual_rank: int | None = None`, to_dict/from_dict; save `"manual_rank"` only when set; a non-int or < 1 loads as None), `organizer/services/profile_store.py` (VERSION 14), `organizer/services/organ_components/keyboards.py`, `organizer/services/organ_service.py`, `organizer/ui/panels/keyboards_panel.py`, `CLAUDE.md`
- Test: create `tests/test_manual_order.py`; update `== 13` version assertions in `tests/test_profiles.py`, `test_noise_role.py`, `test_sample_ref.py`, `test_engine_options.py`

**Interfaces — Produces:**
- `organizer.models.manual_order(keyboards: list[OrganKeyboard]) -> list[OrganKeyboard]`: manuals only, lowest first; by `manual_rank`, unranked after ranked in list order.
- `OrganService.set_manual_rank(keyboard_id: str, rank: int) -> None`: 1-based; swaps with the holder of `rank`, then gives every manual an explicit rank 1..n; `ValueError` for the pedal or a rank outside 1..n.

- [ ] **Step 1: Write the failing tests**

```python
def test_order_defaults_to_creation(tmp_path):
    organ = OrganService(tmp_path / "o.json")
    a = organ.add_keyboard("A", "Manual", "d")
    organ.add_keyboard("P", "Pedal", "d2")
    b = organ.add_keyboard("B", "Manual", "d3")
    assert manual_order(organ.state.keyboards) == [a, b]

def test_choosing_a_taken_number_swaps_and_persists(tmp_path):
    ...  # same setup; organ.set_manual_rank(a.object_id, 2)
    assert manual_order(organ.state.keyboards) == [b, a]
    assert (a.manual_rank, b.manual_rank) == (2, 1)
    assert [k.manual_rank for k in OrganService(tmp_path / "o.json").state.keyboards] == [2, None, 1]

def test_pedal_has_no_rank(tmp_path):
    with pytest.raises(ValueError):
        organ.set_manual_rank(pedal.object_id, 1)
```

Plus a UI test (`make_window`): each manual card has `QComboBox#keyboard-manual-rank` with items `I`, `II`; the pedal card has none; choosing `II` on the first card swaps both.

- [ ] **Step 2:** run → FAIL. **Step 3:** implement; combo is a `SafeComboBox` with Roman numerals up to `MAX_ORGAN_KEYBOARDS`, label "Manual".
- [ ] **Step 4:** `python -m pytest -q` → PASS. **Step 5:** Commit `feat: manual hierarchy (profile version 14)`.

### Task 4: General Coupler (model and host)

**Files:**
- Modify: `organizer/models/organ_objects.py`, `organizer/services/organ_components/{cancelers,keyboards,combinations,requests,panic,crescendo}.py`, `organizer/services/organ_service.py`, `organizer/services/midi_components/engine_adapter.py` (`_intercept_press`)
- Test: create `tests/test_general_coupler.py`

**Interfaces — Consumes:** `manual_order`. **Produces:**
- `OrganState.general_coupler_on: bool` (runtime, default False); `Coupler.general_coupled: bool` (runtime).
- `Coupler.sounds == (is_enabled or general_coupled) and not cancelled`.
- `organizer.models.pyramid_keys(keyboards) -> set[tuple[str, str, int]]`: `(higher_manual_id, lower_id, 0)` for every pair, the pedal below all manuals.
- `OrganService.set_general_coupler(on: bool, confirmed: bool = False) -> bool`, `OrganService.general_coupler_on -> bool`. Control id `midi_control_id("general-coupler")`.

`refresh_cancellations` sets `general_coupled` from `general_coupler_on` and `pyramid_keys`. The setter goes through `CancelerManager.transition`, whose coupler condition becomes: `sounds` differs and (`cancelled` or `general_coupled` changed).

- [ ] **Step 1: Write the failing tests** (setup: manuals I, II, pedal P; `FakeEngine` + `EngineAdapter` as in `tests/test_cancelers.py`)

```python
def test_pyramid_keys():
    assert pyramid_keys(organ.state.keyboards) == {(II, I, 0), (II, P, 0), (I, P, 0)}

def test_gc_sounds_without_changing_the_switches():
    organ.set_general_coupler(True)
    c = coupler((II, I, 0))
    assert c.sounds and not c.is_enabled and not c.enabled
    assert (coupler_key(c), 1, {"host"}) in engine.unconfirmed
    organ.set_general_coupler(False)
    assert engine.unconfirmed[-1][1] == 0 and not c.sounds

def test_hand_off_under_gc_is_model_only():
    organ.set_coupler(II, I, 0, True); organ.set_general_coupler(True)
    sent = len(engine.requests) + len(engine.unconfirmed)
    organ.set_coupler(II, I, 0, False)
    assert len(engine.requests) + len(engine.unconfirmed) == sent
    assert coupler((II, I, 0)).sounds
    organ.set_general_coupler(False)
    assert engine.unconfirmed[-1][:2] == (coupler_key(coupler((II, I, 0))), 0)

def test_c_switch_silences_gc():
    organ.set_general_coupler(True); organ.set_group("couplers", "general", False)
    assert not coupler((II, I, 0)).sounds

def test_combination_set_ignores_gc():
    organ.set_general_coupler(True); organ.save_combination(1)
    assert organ.combination_states(1).coupler_states[(II, I, 0)] is False

def test_panic_turns_gc_off():
    organ.set_general_coupler(True); organ.panic_reset_registers()
    assert organ.general_coupler_on is False
```

Also: a host/device `external` Off of a GC-coupled coupler is answered On (mirror of the `cancelled` branch in `_set_model`), and a device press on it is not forwarded to the host.

- [ ] **Step 2:** run → FAIL.
- [ ] **Step 3:** Implement. Every place that would *request or send* a coupler's `is_enabled` to the host treats `general_coupled` as model-only: `KeyboardManager.set_coupler`, `CombinationManager.set_combination_states`, `flush_effective_changes`, `_current_value`, `_intercept_press`. `CrescendoManager._state_with_stages` carries `general_coupler_on` like the group switches; `PanicManager` clears it.
- [ ] **Step 4:** `python -m pytest -q` → PASS. **Step 5:** Commit `feat: General Coupler`.

### Task 5: Fixed pistons (model and service)

**Files:**
- Create: `organizer/models/pistons.py`
- Modify: `organizer/services/organ_components/{generals,midi_assignments,voices,keyboards}.py`, `organizer/services/organ_service.py`
- Test: create `tests/test_pistons.py`

**Interfaces — Consumes:** `pyramid_keys`. **Produces:**
- `PISTONS: tuple[str, ...] = ("mp", "mf", "f", "ff", "tt", "rt")`, labels `name.upper()`.
- `piston_id(name: str) -> str` (`f"piston:{name}"`), `piston_name(general_id: str | None) -> str | None`.
- `piston_registration(state: OrganState, name: str) -> RegisterGeneral` with `general_id=piston_id(name)`.
- `OrganService.set_piston(name: str, on: bool, confirmed: bool = False) -> bool`, `trigger_piston(name) -> None`, `active_piston -> str | None`, `release_piston() -> None`. Control id `midi_control_id("piston", name)`.

The piston id is stored in `active_general_id`; `GeneralManager._general` returns `piston_registration` for it, so apply/panic/intercept need no new path. The control id used for requests and `_general_switched_off` comes from one helper that maps a piston id to the `piston` kind. Under a piston, tremolo `general_enabled` stays `None`.

- [ ] **Step 1: Write the failing tests.** Instrument: manuals I, II, pedal P. I: `Principal 8` (PRINCIPAL), `Octave 4`, `Mixture` (MIXTURE, no footage), `Trompet 8` (REED, anches=True), `Krummhorn 8` (REED, anches=False). P: `Subbass 16`, `Bass 8`, `Choral 4`.

```python
@pytest.mark.parametrize("name, expected", [
    ("mp", {"Principal 8", "Subbass 16", "Bass 8"}),
    ("mf", {"Principal 8", "Octave 4", "Krummhorn 8", "Subbass 16", "Bass 8", "Choral 4"}),
    ("f",  ALL - {"Mixture"}),
    ("ff", ALL),
    ("tt", ALL),
    ("rt", {"Trompet 8", "Krummhorn 8"}),
])
def test_stops(name, expected): ...  # {v.name for v if piston_registration(...).voice_states[id]}

def test_couplers():
    on = {k for k, v in piston_registration(state, "ff").coupler_states.items() if v}
    assert on == {(II, I, 0), (II, P, 0), (I, P, 0), (I, I, 0), (II, II, 0), (P, P, 0)}
    tt = {k for k, v in piston_registration(state, "tt").coupler_states.items() if v}
    assert tt == on | {c.key for c in state.couplers if c.octave_shift}

def test_engage_release_keeps_the_hand_registration():
    octave.enabled = True
    organ.trigger_piston("rt")
    assert organ.active_piston == "rt" and trompet.is_enabled and not octave.is_enabled
    assert octave.enabled and not trompet.enabled
    organ.trigger_piston("rt")
    assert organ.active_piston is None and octave.is_enabled and not trompet.is_enabled

def test_one_piston_or_general_at_a_time():
    organ.trigger_general(g.general_id); organ.trigger_piston("ff")
    assert organ.active_general_id == "piston:ff"
    organ.trigger_general(g.general_id)
    assert organ.active_piston is None

def test_tremolo_hand_state_survives():
    organ.set_tremolo_enabled(I, True); organ.trigger_piston("ff")
    assert organ.tremolo_enabled(I)
```

Also: changing a voice's footage from `8` to `4` while MP is active silences it; adding a reed while RT is active draws it; a Reed canceler silences RT's reeds; `panic_reset_registers` leaves `active_piston is None`; a Set under FF stores all voices True.

- [ ] **Step 2:** run → FAIL. **Step 3:** implement; footage rules compare `footage_value(voice.footage)` with 8 (and 16 on the pedal). Voice edits (type, footage, anches) and keyboard voice changes call one `refresh_piston()` that re-applies and flushes effective changes.
- [ ] **Step 4:** `python -m pytest -q` → PASS. **Step 5:** Commit `feat: fixed pistons MP MF F FF TT RT`.

### Task 6: Recall releases a piston; Random Voices

**Files:**
- Modify: `organizer/services/organ_components/combinations.py`, `organizer/services/combination_controller.py`, `organizer/services/organ_service.py`
- Test: `tests/test_pistons.py`, `tests/test_combination_controller.py`

**Interfaces — Produces:** `OrganService.random_registration(rng: random.Random | None = None) -> None`.

- [ ] **Step 1: Write the failing tests**

```python
def test_recall_releases_a_piston_but_not_a_general():
    organ.trigger_piston("ff"); controller.trigger()
    assert organ.active_piston is None
    organ.trigger_general(g.general_id); controller.trigger()
    assert organ.active_general_id == g.general_id

# same "releases a piston" assertion for controller.reset(), controller.cancel(), organ.recall_divisional(0, I, 0) with a stored divisional

def test_reset_and_cancel_turn_gc_off_recall_does_not(): ...

def test_random_writes_the_hand_registration():
    organ.set_general_coupler(True); organ.set_coupler(II, I, 0, True); organ.trigger_general(g.general_id)
    organ.set_tremolo_enabled(I, True)
    organ.random_registration(random.Random(1))
    assert organ.active_general_id is None and not organ.general_coupler_on
    assert {c.key for c in organ.state.couplers if c.enabled} == {(I, I, 0), (II, II, 0), (P, P, 0)}
    assert organ.tremolo_enabled(I)
    drawn = {i for i, v in organ.state.voices.items() if v.enabled}
    assert 0 < len(drawn) < len(organ.state.voices)

def test_recalling_after_random_restores(): ...  # save_combination(0), random, controller.trigger(), enabled set equals the saved one
```

- [ ] **Step 2:** run → FAIL.
- [ ] **Step 3:** `set_combination_states` and `recall_divisional` call `release_piston()` first. `reset()` calls `set_general_coupler(False)`. `random_registration`: release any active General/piston (with its Off to devices), GC off, then `set_combination_states` with `rng.random() < 0.5` for each voice carried by a keyboard and not locked, couplers `is_default_on_coupler(key)`, no tremolos.
- [ ] **Step 4:** `python -m pytest -q` → PASS. **Step 5:** Commit `feat: recall releases pistons; random registration`.

### Task 7: MIDI assignment for pistons, GC and RV

**Files:**
- Modify: `organizer/models/organ_objects.py` (`random_control_id()`, `is_button_control`), `organizer/services/organ_components/midi_assignments.py` (`midi_control_ids`, `midi_control_states`, `set_midi_control_state`), `organizer/services/organ_service.py` (`_apply_assigned_midi_change`), `organizer/services/midi_components/{engine_adapter.py (`build_routes` assigned list), assignments.py (`ENGINE_APPLIED_KINDS` += "piston", "general-coupler")}`, `organizer/ui/main_window.py` (`_control_state_changed`, `_control_panels`, `_assignment_message_received`), `organizer/ui/panels/{combinations_panel.py, generals_panel.py}`
- Test: create `tests/test_piston_midi.py` (mirror the setup of `tests/test_midi_assignments.py`)

**Interfaces — Produces:** control ids `midi_control_id("piston", name)`, `midi_control_id("general-coupler")`, `midi_control_id("random")`; labels `"Piston: TT"`, `"General Coupler"`, `"Random voices"`. Generals tab: `QGroupBox#pistons` with a button per control, object names `piston-assign-mp` … `piston-assign-gc`, `piston-assign-rv`, each `_make_midi_assignable`; clicking it also operates the control.

- [ ] **Step 1: Write the failing tests:** the six piston ids, GC and random are in `midi_control_ids()`; an assigned Note On from a device without OUT engages the piston and Note Off releases it; with a confirming device the piston is not active until the echo, and after a timeout is still inactive; switching piston → General sends Off on the piston's note; GC toggles the same way; an assigned RV Note On calls `random_registration` once and Note Off does nothing; an assignment on a piston survives reload.
- [ ] **Step 2:** run → FAIL. **Step 3:** implement, following how `general` (toggle) and `combination` buttons (RV) are handled at each listed site.
- [ ] **Step 4:** `python -m pytest -q` → PASS. **Step 5:** Commit `feat: MIDI assignment of pistons, General Coupler and Random`.

### Task 8: Console buttons

**Files:**
- Modify: `organizer/ui/widgets/console_view.py` (`_console_build_generals`, `_console_build_couplers`, `_console_build_general_cancelers`, `_console_update_states`, `_console_fingerprint`), `organizer/ui/console_layout.py` only if the fit needs it, `organizer/ui/panels/console_panel.py` if a name must be forwarded, `CLAUDE.md`
- Test: create `tests/test_console_pistons.py` (setup as `tests/test_console_combinations.py`)

**Interfaces — Produces:** object names `console-piston-mp|mf|f|ff|tt|rt` (checkable `QPushButton`, after `console-general-hr`, before the Generals, width 56 so seven fit), `console-general-coupler` (checkable, first row of the Couplers panel, text `GC`), `console-random` (`GroupSwitchTile("RV")`, not checkable, after a stretch at the right end of `console-cancelers-general-row`, tooltip `Random voices`).

- [ ] **Step 1: Write the failing tests:** order HR, MP, MF, F, FF, TT, RT by x; click `console-piston-tt` → checked, HR unchecked, register toggles unchanged and no General lamp lit; HR releases it; GC click toggles `organ.general_coupler_on` and coupler toggles stay unchecked; RV is right of `console-canceler-general-octaves` by more than the switch spacing and calls `random_registration`; the second console window shows the same states; at window width 900 every piston button lies inside `console-generals`.
- [ ] **Step 2:** run → FAIL. **Step 3:** implement; actions go through `window._perform`, refresh with `_console_refresh`, pulse the control output as the combination buttons do for RV.
- [ ] **Step 4:** `python -m pytest -q` → PASS. **Step 5:** Commit `feat: pistons, GC and RV on the Console`.

---

# Stage 3: Sostenuto

### Task 9: Sostenuto in the MIDI driver

**Files:**
- Create: `midi/sostenuto.py`
- Modify: `midi/couplers.py` (`couple_message`, `_key_notes`, `_held_outputs`), `midi/driver.py`, `midi/README.md`
- Test: create `tests/test_sostenuto.py` (use `rig`, `play`, `sync` from `tests/test_keyboard_inputs.py`)

**Interfaces — Produces:** `MidiDriver.set_sostenuto(channels: Iterable[int]) -> None` (logical 1..16, the full set; thread-safe, sends the resulting messages).

Approach: on a release of a key that feeds a sostenuto channel, first add a held press `("\0sostenuto", channel, note)` in `_note_holds` (once per channel/note), then release the real key — the output never stops, and `_key_notes` returns `[(channel, note)]` for held presses so couplers, transposer and retargeting apply. A press on a sostenuto channel with no physical key down on it first releases that channel's held presses.

- [ ] **Step 1: Write the failing tests** (one plain keyboard on channel `ch`, `midi.driver.set_sostenuto({ch})`)

```python
on, off = lambda n: [0x90, n, 64], lambda n: [0x80, n, 0]

def test_released_chord_holds_until_the_next_one():
    assert play(midi, "Keys", on(60), on(64), off(60), off(64)) == [(ch, 60, True), (ch, 64, True)]
    assert play(midi, "Keys", on(67)) == [(ch, 60, False), (ch, 64, False), (ch, 67, True)]

def test_group_grows_while_any_key_is_down():
    heard = play(midi, "Keys", on(48), on(60), off(60), on(62), off(62))
    assert all(state for _, _, state in heard)

def test_same_note_again_in_a_new_group_restarts():
    play(midi, "Keys", on(60), off(60))
    assert play(midi, "Keys", on(60)) == [(ch, 60, False), (ch, 60, True)]

def test_turning_off_keeps_physical_keys():
    play(midi, "Keys", on(48), on(60), off(60))
    # listen while calling set_sostenuto(()): only (ch, 60, False)

def test_coupler_added_while_held_sounds_the_note_and_transposer_moves_it(): ...

def test_split_key_holds_only_the_sostenuto_keyboard():
    # two keyboards whose KeyboardInput ranges both cover note 60; sostenuto on the first only
    play(midi, "Keys", on(60))
    assert play(midi, "Keys", off(60)) == [(second.channel, 60, False)]
```

Also: `panic(release_holds=True)` forgets held notes.

- [ ] **Step 2:** run → FAIL. **Step 3:** implement.
- [ ] **Step 4:** `python -m pytest tests/test_sostenuto.py tests/test_driver.py tests/test_communication_driver.py tests/test_keyboard_inputs.py -q` → PASS. **Step 5:** Commit `feat: sostenuto in the MIDI driver`.

### Task 10: Sostenuto in the app

**Files:**
- Modify: `organizer/models/organ_objects.py` (`OrganKeyboard.sostenuto_on: bool`, runtime), `organizer/services/organ_components/{cancelers or keyboards, panic, midi_assignments, keyboards}.py`, `organizer/services/organ_service.py`, `organizer/services/midi_components/{organ_output,engine_adapter,assignments}.py`, `organizer/services/midi_service.py`, `organizer/ui/{console_layout.py, widgets/console_view.py, widgets/console_toggle.py, panels/generals_panel.py, main_window.py}`, `CLAUDE.md`
- Test: create `tests/test_sostenuto_app.py`; update `tests/test_console_layout.py`

**Interfaces — Consumes:** `driver.set_sostenuto`. **Produces:** `OrganService.set_sostenuto(keyboard_id: str, on: bool, confirmed: bool = False) -> bool`, `release_sostenuto() -> None`; control id `midi_control_id("sostenuto", keyboard_id)`, label `"<keyboard>: Sostenuto"`; widgets `console-sostenuto-<keyboard_id>` (`GroupSwitchTile("S")`) and `piston-assign-sostenuto-<keyboard_id>`.

- Keyboards sharing a logical channel are one physical keyboard: setting one sets all of them.
- `OrganOutput` sends the channel set wherever it sends couplers.
- `release_sostenuto()` is called by: Panic (both), `MidiService` wherever it emits `note_inputs_reset`, and keyboard device / channel / inputs changes. A profile load starts with it off.
- `console_layout`: `SWITCH_COUNT` 7 for keyboard rows, plus an 8 px set-apart gap; `GROUP_MIN_WIDTH` follows (246). The General row keeps six tiles plus RV.

- [ ] **Step 1: Write the failing tests:** tile click → `keyboard.sostenuto_on` and `driver` receives `{channel}`; the tile is right of `console-canceler-<id>-octaves` with a wider gap; each of panic_registers, panic_keyboards, rescan completion, `set_keyboard_inputs`, a device change and a profile switch leaves it off and the driver set empty; a shared-device keyboard follows; the second console window has the same tile and state; MIDI assignment toggles it and sends lamp feedback; at window width 900 with three keyboards no tile is clipped by its group.
- [ ] **Step 2:** run → FAIL. **Step 3:** implement as Task 7 did for `general-coupler`.
- [ ] **Step 4:** `python -m pytest -q` → PASS. **Step 5:** Check that recorded playback of a take made with Sostenuto and GC sounds each note once (`play_keyboard_message` bypasses the holds); add `test_playback_is_not_sustained` asserting one On and one Off per recorded note. **Step 6:** Commit `feat: sostenuto per keyboard`.
