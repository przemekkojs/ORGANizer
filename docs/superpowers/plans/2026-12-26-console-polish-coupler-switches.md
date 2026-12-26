# Console Polish and Coupler Switches Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Global and per-keyboard Couplers (C) and Octaves (O) switches, plus five cosmetic fixes to Registers and Console.

**Architecture:** C/O are two new "group kinds" beside Anches/Fonds in `CancelerManager`. A coupler gets a runtime `cancelled` flag: `is_enabled` stays its own state, the new `sounds` is what reaches the host and the internal routing. The cosmetics are local UI changes.

**Tech Stack:** Python 3.11, PySide6, pytest (offscreen Qt, fakes in `tests/fakes.py`).

**Spec:** `docs/superpowers/specs/2026-12-26-console-polish-coupler-switches-design.md`

## Global Constraints

- C covers unison couplers between different keyboards and bass/melody; O covers super and sub, a keyboard's own included. A keyboard's own unison is affected by neither.
- A keyboard's pair acts on couplers whose `destination_id` is that keyboard. A coupler sounds only if the general and the keyboard switch both allow it.
- Both default ON, runtime only (never saved, reset on profile load); Panic leaves them alone.
- Switching off never changes a coupler's own state; combinations, Generals, Crescendo, recording and MIDI lamps use the own state.
- Labels: "Reeds off", "Mixtures off", "Anches", "Fonds", "Couplers", "Octaves"; tiles `R M A F C O`.
- Coupler group gap 8 px (`2 * GAP`). Transposer `Transposer [<] 0 [>] [0]`, range -11..+11. Combinations digits shrink; Console fits about 970 px.
- No user manual update. Theme colors only through roles. No raw Qt combo/spin inputs.

## Review Focus

- A General or combination recall while C/O is off: the host must hear no coupler On, and saving then must store the couplers as on. (Task 1)
- A keyboard added while the general C is off: its new couplers must be silent too. (Task 1)
- Keys held while C/O is toggled: coupled notes stop and come back, none hangs. (Task 1, routing test)
- Crescendo config load/delete-active: C/O positions survive, like Anches/Fonds. (Task 1)
- A narrow second console window or many keyboards: the six-tile row must not overlap or clip. (Task 2)

---

### Task 1: Coupler suppression in model and services

**Files:**
- Modify: `organizer/models/organ_objects.py` (`OrganKeyboard`, `OrganState`, `Coupler`, `refresh_cancellations`)
- Modify: `organizer/services/organ_components/{cancelers,keyboards,combinations,requests,crescendo,midi_assignments}.py`
- Modify: `organizer/services/midi_components/{organ_output,engine_adapter}.py`, `organizer/services/midi_service.py`
- Test: `tests/test_coupler_switches.py` (new)

**Interfaces:**
- Produces: `OrganKeyboard.couplers_on`, `.octaves_on`, `OrganState.general_couplers_on`, `.general_octaves_on` (bool, True); `Coupler.cancelled: bool` (runtime, `compare=False`); `Coupler.sounds -> bool` = `is_enabled and not cancelled`; `organ.set_group("couplers"|"octaves", scope, on)` and `group_state(...)`; control ids `midi_control_id("canceler", "couplers"|"octaves", scope)`, MIDI labels `"<scope>: Couplers"` / `"<scope>: Octaves"`.
- Note: `requests.is_suppressed("couplers")` is an unrelated, existing concept (hand toggles under a General). Do not reuse it.

- [ ] **Step 1: Write the failing tests.** Fixture like `_setup` in `tests/test_cancelers.py`: keyboards `great`, `swell`, `FakeEngine` with `EngineAdapter`; `c(src, dst, shift, mode)` finds a coupler.

```python
@pytest.mark.parametrize("kind,silenced", [
    ("couplers", {"II/I", "II/I B"}),
    ("octaves", {"II/I-Super", "I-Sub"}),
])
@pytest.mark.parametrize("scope", ["general", "great"])
def test_switch_silences_only_its_couplers(...):
    # enabled: I/I, II/I, II/I bass, II/I super, I sub, I/II (destination II)
    # after set_group(kind, scope, False): exactly `silenced` are cancelled
    # (keyboard scope) ; general scope also silences I/II for "couplers";
    # every coupler.is_enabled stays True; I/I never cancelled
def test_switch_sends_host_off_then_on_unconfirmed       # engine.unconfirmed == [(coupler key, 0, {"host"})], engine.requests == []
def test_both_scopes_must_allow
def test_hand_toggle_while_off_is_model_only             # set_coupler: enabled changes, no request, no send
def test_recall_and_general_send_no_on_while_off
def test_saving_combination_while_off_keeps_coupler_on
def test_external_host_on_while_off_is_answered_off      # as test_external_host_on_for_cancelled_voice_is_silenced_again
def test_keyboard_added_while_off_has_silent_couplers
def test_switches_are_not_saved_and_reset_on_load        # no "couplers_on"/"octaves_on" in state.to_dict()
def test_crescendo_config_load_keeps_switches
def test_midi_ids_listed_and_assignable                  # as test_canceler_ids_listed_assignable_and_pruned_with_keyboard
def test_routing_drops_and_restores_cancelled_couplers   # MidiService + FakeRtMidi: the driver's keyboard routes lose II/I while off and regain it; with a key held the coupled Note Off / On is emitted
```

- [ ] **Step 2: Run** `python -m pytest tests/test_coupler_switches.py -q`. Expected: FAIL (unknown group kind).
- [ ] **Step 3: Implement.**
  - `refresh_cancellations` also sets `coupler.cancelled`. Switch of a coupler: none if `source_id == destination_id and octave_shift == 0`; `octaves` if `octave_shift != 0`; else `couplers`. Make sure it runs after couplers are (re)created.
  - `GROUP_KINDS = ("anches", "fonds", "couplers", "octaves")`; `transition` also sends the host the couplers whose `cancelled` and `sounds` changed.
  - Sounding paths use `sounds`: `organ_output.py` routes, the startup send in `midi_service.py` (which also sends the two new switch states).
  - Request paths leave a cancelled coupler model-only (`set_coupler`, recall, `flush_effective_changes`); `_set_model` answers an On on a cancelled coupler with `send_host(control_id, 0)`, as for voices.
  - Add the kinds where `"anches", "fonds"` are listed: `engine_adapter.py` (~213), `midi_assignments.py` (~240), `_canceler_ids`; `crescendo.py` (~180) preserves the new flags.
- [ ] **Step 4: Run** `python -m pytest tests/test_coupler_switches.py tests/test_cancelers.py tests/test_combinations.py tests/test_generals.py tests/test_group_startup.py tests/test_panic.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat: couplers and octaves switches in model and services`.

### Task 2: C and O tiles in the Console

**Files:**
- Modify: `organizer/ui/widgets/console_toggle.py` (`SWITCHES`), `organizer/ui/console_layout.py`, `organizer/ui/widgets/console_view.py`
- Test: `tests/test_console_tab.py`, `tests/test_console_layout.py`

**Interfaces:**
- Consumes: Task 1 group kinds.
- Produces: `SWITCHES` gains `("couplers", "C", "Couplers")`, `("octaves", "O", "Octaves")`; `SWITCH_COUNT = 6`; `GROUP_MIN_WIDTH = 200` (six 30 px tiles, five 4 px gaps); `fit(..., min_group_width: int = 0)`.

- [ ] **Step 1: Failing tests.** Update tile texts to `["R","M","A","F","C","O"]` and `(30, 6, 2)`; add `test_console_c_tile_calls_set_group` (click `console-canceler-couplers`, `organ.group_state` is False, tile unchecked, coupler toggle stays checked); add `test_fit_respects_min_group_width` (4 groups, width that only fits them at 182 px: the plan's tiles leave each group at least 200 px, or `scroll` is True); add a geometry test that the six tiles of a one-register keyboard group lie inside the group, for each `ButtonSize`.
- [ ] **Step 2: Run** `python -m pytest tests/test_console_tab.py tests/test_console_layout.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.** Groups use `setMinimumWidth(GROUP_MIN_WIDTH)`; `fit` counts a group as `max(column width, min_group_width)`. Do not raise `group_reserve_columns` (Medium stays at 2 tile columns). Check `_group_toggled` paths (`console_view.py` ~1000) for the two new kinds.
- [ ] **Step 4: Run** the same command plus `tests/test_console_toggle_sizes.py tests/test_console_window.py`. Expected: PASS.
- [ ] **Step 5: Commit** `feat: C and O tiles in the Console`.

### Task 3: Ordinary switches in Registers

**Files:**
- Modify: `organizer/ui/panels/voices_panel.py` (`_canceler_row`, `_sync_cancelers`, `_group_toggled`)
- Test: `tests/test_cancelers_ui.py`, `tests/test_voices_panel.py`

**Interfaces:**
- Consumes: `SWITCHES` (kind, letter, label) from Task 2.
- Produces: `QCheckBox` objects with the unchanged names `canceler[-general]-<kind>`, text = label.

- [ ] **Step 1: Failing tests.** `_boxes` finds `QCheckBox`; assert the six texts in order for general and per keyboard; `test_couplers_box_toggles_group` (uncheck `canceler-general-couplers` → `organ.group_state` False, the coupler's own checkbox stays checked); the context-menu MIDI assignment control id of the Octaves box is `midi_control_id("canceler","octaves","general")`.
- [ ] **Step 2: Run** `python -m pytest tests/test_cancelers_ui.py tests/test_voices_panel.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** the row with the same widget class and styling as the voice toggle on that panel; `("anches","fonds","couplers","octaves")` go to `_group_toggled`/`group_state` (use `GROUP_KINDS`). C/O also need the coupler grid unchanged and the Console refreshed.
- [ ] **Step 4: Run** the same command plus `tests/test_refresh_scopes.py`. Expected: PASS.
- [ ] **Step 5: Commit** `feat: Registers switches are ordinary checkboxes with names`.

### Task 4: Gap between coupler groups

**Files:**
- Modify: `organizer/ui/console_layout.py`, `organizer/ui/widgets/console_view.py` (`_console_build_couplers`, `_console_apply_scale`)
- Test: `tests/test_console_layout.py`, `tests/test_console_tab.py`

**Interfaces:**
- Produces: `coupler_cells(groups: Sequence[int], columns: int) -> list[tuple[int, int]]` (grid cell per toggle). Groups are unison, super, sub, B/M (empty ones omitted). If `sum(groups) <= columns`: one row, one skipped column between groups. Otherwise each group starts on its own row(s), one skipped row between groups. `fit`'s `coupler_count` accepts per block a list of group sizes and counts rows the same way.

- [ ] **Step 1: Failing tests.**

```python
def test_coupler_cells():
    assert coupler_cells([2, 1], 5) == [(0, 0), (0, 1), (0, 3)]
    assert coupler_cells([3, 1], 2) == [(0, 0), (0, 1), (1, 0), (3, 0)]
```

plus a geometry test on a shown Console: horizontal distance between the last unison and first super tile is `2 * GAP`, between two unison tiles `GAP`; and a `fit` test that a wrapped block's height includes the gap rows.
- [ ] **Step 2: Run** `python -m pytest tests/test_console_layout.py tests/test_console_tab.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement**, deriving a coupler's group from `(mode, octave_shift)`; size the skipped row/column so the visible distance is 8 px.
- [ ] **Step 4: Run** the same command plus `tests/test_coupler_order.py tests/test_console_split.py`. Expected: PASS.
- [ ] **Step 5: Commit** `feat: gap between coupler groups in the Console`.

### Task 5: Transposer buttons

**Files:**
- Modify: `organizer/ui/panels/record_controls.py`, `organizer/styles/console.qss` if needed
- Test: `tests/test_transposer.py`, `tests/test_console_window.py`

**Interfaces:**
- Produces: in a widget `console-transpose`: label "Transposer", `console-transpose-down` (`ArrowButton`), `QLabel#console-transpose-value`, `console-transpose-up`, `console-transpose-reset` (text "0", `compact` property). `_sync_transpose_box()` keeps its name.

- [ ] **Step 1: Failing test** (replaces the spin box part of `test_console_box_and_panic`): value text "0"; up → "+1", `midi.transpose == 1`; reset → "0"; twelve downs → "-11", down disabled, `midi.transpose == -11`; `_panic_keyboards()` → "0", down enabled.
- [ ] **Step 2: Run** `python -m pytest tests/test_transposer.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** (bounds `MAX_TRANSPOSE`; value format `f"{n:+d}" if n else "0"`).
- [ ] **Step 4: Run** `python -m pytest tests/test_transposer.py tests/test_console_window.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat: transposer with arrows and a zero button`.

### Task 6: Concert mode name and narrow screens

**Files:**
- Modify: `organizer/ui/widgets/console_view.py`, `organizer/ui/main_window.py` (`_set_concert_mode`)
- Modify: `CLAUDE.md` (switches C/O, `Coupler.sounds`, transposer, title row)
- Test: `tests/test_concert_mode.py`, `tests/test_console_combinations.py`, `tests/test_console_tab.py`

**Interfaces:**
- Produces: the title row (name + Concert button) sits above `console-scroll`, not inside it; `ConsoleView.set_concert(enabled: bool)` hides the name label (the button stays) and survives rebuilds; digit side is recomputed in `_console_apply_scale` with `digit_square_side(block_height, available_side_width, GAP)`.

- [ ] **Step 1: Failing tests.** `console-profile-name` hidden in concert mode, also after `_console_build()` and in the second window's view, visible after leaving. At window width 1000 the scroll content is no wider than the viewport, digit side < 35 and >= 26, and the right edge of `concert-mode` is inside `console_page`; at width 1600 the digit side is 35. Update the content-children order test (`test_console_tab.py` ~186).
- [ ] **Step 2: Run** `python -m pytest tests/test_concert_mode.py tests/test_console_combinations.py tests/test_console_tab.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.** `available_side_width = (viewport - CONSOLE_MARGIN - bar_width - 6 * GAP) // 2`; the side holders stay equal (`side_block_width`). The title row leaves `_console_fixed_height`. Replace the title row on each rebuild. Then edit `CLAUDE.md`.
- [ ] **Step 4: Run** `python -m pytest -q`. Expected: all PASS (report any failure as it is).
- [ ] **Step 5: Commit** `feat: concert mode hides the name; Console fits narrow screens`.
