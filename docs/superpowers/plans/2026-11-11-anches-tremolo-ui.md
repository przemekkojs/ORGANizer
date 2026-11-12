# Anches/Fonds, Tremolo, couplers, Crescendo auto-fill Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add Anches/Fonds group switches, a per-keyboard Tremolo control, ordered couplers with sane defaults, Crescendo auto-fill, and fix console keyboard order persistence.

**Architecture:** Model changes in `organizer/models`, logic in `OrganService` components (facade keeps public/private names tests use), UI in panel mixins and widgets. Group cancellation extends `OrganState.refresh_cancellations` so every send path already respects it. Tremolo is a model-only toggle per keyboard (no `ControlKey`, no engine confirmation) with assignment feedback and incoming handling.

**Tech Stack:** Python 3.11, PySide6, pytest (`python -m pytest`; tests use fakes, no hardware).

**Spec:** `docs/superpowers/specs/2026-11-11-anches-tremolo-ui-design.md` (read it first; every task implements part of it).

## Global Constraints

- Follow CLAUDE.md: facade + components, private names tests use stay on facades; theme roles only (never hardcode colors); no `QMessageBox`; `midi/` and `sound/` untouched.
- New profile/combination/crescendo fields are additive; missing = default (no version bump). Existing profiles load with `Voice.anches=False`, no tremolo data.
- A/F default ON at every start/profile load, never persisted, no MIDI output, not assignable, not in Generals/Crescendo/combinations.
- R/M ON = voices silent; A/F ON = group sounds. R/M take priority.
- Switch tiles 30x30 px with one letter (R, M, A, F), no indicator dots, four fit beside two voice-tile columns.
- Coupler default: same-keyboard unison ON, all others OFF; stored states are kept.
- Run `python -m pytest -q` before every commit; commit messages end with `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`.

## Review Focus

- Removing a keyboard that has a tremolo/stage entries must not leave dangling tremolo data (tests in Task 7/8).
- Loading an old profile (no `anches`, no `tremolos`, no `tremolo_actions`) must work (Task 4, 7, 8).
- Voice carried by two keyboards, one with group off: cancelled (Task 4).
- Crescendo: cascade when the later stage list is shorter/empty, and add-stage at the 128-stage limit (Task 3).
- Coupler order after the user reorders Console keyboards (Task 6).
- Startup send when no device has an OUT: no error (Task 2).

---

### Task 1: Persist console keyboard order in the active profile

**Files:**
- Modify: `organizer/services/organ_components/keyboards.py:68-78` (`move_console_keyboard`)
- Test: `tests/test_console_order_persistence.py`

**Interfaces:** Produces: `move_console_keyboard(object_id: str, delta: int) -> None` now also persists the active profile.

- [ ] **Step 1: Failing test** `test_order_survives_restart_with_active_profile`: build `OrganService(tmp_path/"organizer.json")`, `create_profile("P")`, add keyboards A,B,C, `move_console_keyboard(c, -2)`, then a fresh `OrganService(tmp_path/"organizer.json")` (loads last-used profile) and assert `console_keyboard_order() == [c, a, b]`. Check how `tests/test_profiles.py` creates/reloads profiles and copy that pattern.
- [ ] **Step 2:** Run `python -m pytest tests/test_console_order_persistence.py -q`; expect the new test FAIL.
- [ ] **Step 3:** After `host.save()` in `move_console_keyboard`, call `self._ctx.host._persist_active_profile()` when `self._ctx.active_profile_id is not None` (same guard as `OrganService._save_generals`).
- [ ] **Step 4:** Run the same command; expect PASS. Run full suite.
- [ ] **Step 5:** Commit `fix: persist console keyboard order in the active profile`.

### Task 2: Coupler defaults

**Files:**
- Modify: `organizer/services/organ_components/keyboards.py:236-266` (`_regenerate_couplers`)
- Test: `tests/test_organ_service.py` (or `tests/test_midi_couplers.py` for the startup send)

**Interfaces:** Produces: newly generated couplers with `source_id == destination_id and octave_shift == 0` have `enabled=True`; all other new ones `False`. Existing keys keep their stored state.

- [ ] **Step 1: Failing tests:** `test_new_keyboards_get_default_unison_couplers` (2 keyboards: I/I and II/II enabled, all 10 others disabled); `test_existing_coupler_state_is_kept_on_regenerate` (disable I/I explicitly, add a keyboard, I/I still disabled); `test_startup_sends_default_couplers_without_output_device` (MidiService/OrganOutput with no OUT device: no exception; find the existing startup output test in `tests/test_midi_service.py` and extend it so a device with OUT receives Note On on channel 12 for the unison couplers, and the host gets them unconfirmed).
- [ ] **Step 2:** Run them; expect FAIL.
- [ ] **Step 3:** Change the `existing.get(...)` default in `_regenerate_couplers` to `(is_default_on, False, None)`.
- [ ] **Step 4:** If the startup test fails because the initial state isn't sent, fix in `OrganOutput` (services/midi_components) so the full state is sent once at driver start; otherwise no change.
- [ ] **Step 5:** Run suite; commit `feat: default unison couplers on`.

### Task 3: Crescendo auto-fill

**Files:**
- Modify: `organizer/services/organ_components/crescendo.py` (`add_crescendo_stage` :219, `set_crescendo_route` :251)
- Modify: `organizer/ui/widgets/crescendo_matrix.py`, `organizer/ui/panels/crescendo_panel.py` (refresh after cascade)
- Test: `tests/test_crescendo_matrix.py`, `tests/test_organ_service.py`

**Interfaces:** Produces: `set_crescendo_route(stage_id, route_kind, route_id, route_state)` — when `route_state` is True also sets that route True in every later stage; False touches only that stage. `add_crescendo_stage()` copies `voice_actions`/`coupler_actions` of the last stage (all False when none). Task 8 extends both for `route_kind == "tremolo"`.

- [ ] **Step 1: Failing tests:** service test replaying the spec example for one voice: 5 stages, check stage 1 -> [1..5]; uncheck 3 -> [1,2,4,5]; uncheck 2 -> [1,4,5]; check 2 -> [1,2,3,4,5]; add stage 6 -> 1..6; uncheck 6; add 7 -> still 1..5 (7 copies 6 = off); check 6 -> 1..7. Same cascade for a coupler. Cascade on the last stage touches nothing else. Adding a stage at `MAX_CRESCENDO_STAGES` still raises.
- [ ] **Step 2:** Run; expect FAIL.
- [ ] **Step 3:** Implement in the service; copying uses dict copies.
- [ ] **Step 4:** Matrix: after a checked cell, the panel must update all later cells of that row (cells are bare `QCheckBox#crescendo-cell`; sync from state without emitting toggled signals, e.g. `blockSignals`); `append_stage` must build the new column from the copied actions. Add a matrix test that checking a cell checks the later cells' widgets.
- [ ] **Step 5:** Run suite; commit `feat: crescendo cascade and stage duplication`.

### Task 4: Anches voices and Anches/Fonds group logic (model + service)

**Files:**
- Modify: `organizer/models/organ_objects.py` (`Voice`, `OrganKeyboard`, `OrganState.refresh_cancellations`, `to_dict`/`from_dict` via `organizer/models/serialization.py`)
- Modify: `organizer/services/organ_components/cancelers.py`, `organizer/services/organ_components/voices.py` (`add_voice`, `update_voice` accept `anches: bool`), `organizer/services/organ_service.py` (facade)
- Test: `tests/test_cancelers.py`, `tests/test_organ_service.py`, `tests/test_profiles.py`

**Interfaces:**
- Produces: `Voice.anches: bool = False` (persisted as `"anches"`); `OrganKeyboard.anches_on: bool = True`, `OrganKeyboard.fonds_on: bool = True` and `OrganState.general_anches_on: bool = True`, `OrganState.general_fonds_on: bool = True` (all runtime-only, not in `to_dict`); `CancelerManager.group_state(kind: str, scope: str) -> bool` and `set_group(kind: str, scope: str, on: bool) -> bool` with `kind in ("anches", "fonds")`, `scope` a keyboard id or `"general"` (reuse `GENERAL_SCOPE`); `OrganService.group_state` / `set_group` delegate; `OrganService.add_voice(..., anches: bool = False)`, `update_voice(voice_id, *, anches: bool | None = None, ...)`.
- `refresh_cancellations`: per (keyboard, voice) pair, voice is cancelled if existing R/M rules cancel it OR its group switch is off for that keyboard or generally (group = Anches if `voice.anches` else Fonds). `set_group` mutates inside `CancelerManager.transition` (host gets unconfirmed differences, no routing, no `request_change`).

- [ ] **Step 1: Failing tests:** parametrized truth table for spec voices A–H (A,B,C fonds flue; D fonds reed; E fonds mixture; F anches flue; G anches reed; H anches mixture), scenarios 1–6 from the request with expected sounding sets `ABCDEFGH`, `ABCDE`, `ABCDFG`, `ABCEFH`, `ABCF`, `ABC` (drive via `set_canceler` and `set_group`); Fonds-off analog (fonds voices silent); a voice on two keyboards with group off on one is cancelled; `Voice.anches` round-trips through `to_dict`/`from_dict` and an old profile dict loads with `anches=False`; group switches are absent from `to_dict`; after `load_profile` all four switches are True.
- [ ] **Step 2:** Run; expect FAIL.
- [ ] **Step 3:** Implement per Interfaces. Reset runtime switches to True wherever `OrganState` is replaced (profile load/create/import go through `OrganState.from_dict`, defaults suffice).
- [ ] **Step 4:** Run suite; commit `feat: Anches voices and Anches/Fonds group switches`.

### Task 5: Voice dialog, Registers sections, and 30x30 switch tiles

**Files:**
- Modify: `organizer/ui/dialogs/voice_dialog.py` (new "Anches" checkbox; return value includes it), `organizer/ui/panels/voices_panel.py` (`_canceler_row` :112, `_canceler_toggled` :135, voice grid grouped into "Fonds"/"Anches" sections), `organizer/ui/panels/console_panel.py` (`_console_canceler_row` :343, `_console_build_general_cancelers` :363, `_console_toggle_canceler` :669, refresh :615), `organizer/ui/widgets/console_toggle.py` (new `GroupSwitchTile`: 30x30, one letter, checked/unchecked via theme roles), `organizer/ui/console_layout.py` (`CANCELER_TILES` reserve), `organizer/styles/components/console.qss` (+ theme roles in `organizer/themes/*/*.json` if a new role is needed), `organizer/ui/main_window.py` (`_canceler_toggled` plumbing; add `_group_toggled(kind, scope, on)` calling `organ_service.set_group`, refreshing `Panel.VOICES` and the Console)
- Test: `tests/test_voice_dialog.py`, `tests/test_cancelers_ui.py`, `tests/test_console_layout.py`, `tests/test_console_tab.py`, `tests/test_voices_panel.py`, `tests/test_refresh_scopes.py`

**Interfaces:** Consumes: Task 4 `set_group`/`group_state`, `add_voice(anches=)`, `update_voice(anches=)`. Produces: letters R, M, A, F tiles in Console (general panel and each keyboard row) and in Registers rows; A/F tiles are checked = ON; R/M tiles keep "checked = engaged (silencing)".

- [ ] **Step 1: Failing tests:** dialog returns `anches=True` when ticked and shows the stored value when editing; Registers panel lists non-Anches voices under "Fonds" and Anches voices under "Anches"; a tile's size is exactly 30x30 and its text is the single letter; four tiles fit in the width of two 90 px voice columns; toggling A/F tile calls `set_group` and the affected voices' Console lamps update; `console_layout.fit` still returns a valid fit with the new reserve (update the `CANCELER_TILES` expectations); R/M tests adapted to the new tile.
- [ ] **Step 2:** Run; expect FAIL.
- [ ] **Step 3:** Implement. Reuse the existing refresh scopes: group toggles refresh `Panel.VOICES` and Console, add the action to the table in `tests/test_refresh_scopes.py`.
- [ ] **Step 4:** Run suite; manually run `python -m organizer.main` offscreen check via `python -m tools.profile_render` for no regressions.
- [ ] **Step 5:** Commit `feat: Fonds/Anches sections and 30x30 group switch tiles`.

### Task 6: Coupler ordering in Registers

**Files:**
- Create: `organizer/ui/coupler_order.py` (Qt-free)
- Modify: `organizer/ui/panels/voices_panel.py` (coupler grid)
- Test: `tests/test_coupler_order.py`, `tests/test_voices_panel.py`

**Interfaces:** Produces: `ordered_coupler_groups(couplers: list[Coupler], keyboard_order: list[str]) -> list[list[Coupler]]` — one list per destination keyboard (in `keyboard_order`); within a group all unison (`octave_shift == 0`) in source order, then super (`+12`), then sub (`-12`). Keyboards missing from `keyboard_order` are appended in state order.

- [ ] **Step 1: Failing tests:** for keyboards I, II, P: group 1 labels `I/I II/I P/I I/I-Sup II/I-Sup P/I-Sup I/I-Sub II/I-Sub P/I-Sub`, then the II and P groups as in the spec; reordering the Console order (P, I, II) reorders groups and sources.
- [ ] **Step 2:** Run; expect FAIL (module missing).
- [ ] **Step 3:** Implement the function; use it in the Registers coupler grid, one separated block per group, with `organ_service.console_keyboard_order()` as the order. The Registers panel must also rebuild when Console order changes (add `Panel.VOICES` to the refresh of the move-keyboard action in `tests/test_refresh_scopes.py`).
- [ ] **Step 4:** Run suite; commit `feat: ordered couplers grouped by destination keyboard`.

### Task 7: Tremolo model, service and MIDI assignment

**Files:**
- Modify: `organizer/models/organ_objects.py` (`Tremolo` dataclass, `OrganState.tremolos`), `organizer/models/serialization.py`, `organizer/services/organ_components/keyboards.py` (create/remove tremolo with keyboard), new `organizer/services/organ_components/tremolos.py` (`TremoloManager`), `organizer/services/organ_service.py` (facade), `organizer/services/organ_components/midi_assignments.py` (`midi_control_ids`), `organizer/services/midi_components/assignments.py` and `organizer/services/midi_service.py` (`_emit_assignment_message` dispatch, state feedback), `organizer/ui/panels/voices_panel.py` ("Accessoires" section, bottom of each keyboard's Registers with a tremolo toggle and its assignment UI)
- Test: `tests/test_organ_service.py`, `tests/test_midi_assignments.py`, `tests/test_midi_service.py`, `tests/test_voices_panel.py`, `tests/test_profiles.py`

**Interfaces:**
- Produces: `Tremolo(keyboard_id: str, enabled: bool = False, crescendo_enabled: bool = False, general_enabled: bool | None = None)` with `drawn`/`is_enabled` mirroring `Voice` (without `cancelled`); `OrganState.tremolos: dict[str, Tremolo]` keyed by keyboard id, one per keyboard (created in `add_keyboard`, removed in `remove_keyboard`, created on load for keyboards that lack one); persisted as `"tremolos": [{"keyboard_id", "enabled", "crescendo_enabled"}]`; `OrganService.set_tremolo_enabled(keyboard_id: str, enabled: bool) -> bool` and `tremolo_enabled(keyboard_id) -> bool`; control id `midi_control_id("tremolo", keyboard_id)` included in `midi_control_ids()`; model-only apply (no `request_change`), then unconfirmed assignment feedback (Note On/Off, velocity 127) to the assigned devices and the host when an assignment exists; an incoming Note On/Off on the assigned channel/note calls `set_tremolo_enabled`.

- [ ] **Step 1: Failing tests:** keyboard add creates a tremolo, remove deletes it; toggle changes state and `to_dict` round-trips; old profile without `tremolos` loads with one tremolo per keyboard (disabled); with an assignment (ch 5, note 40) toggling sends Note On velocity 127 on ch 5/note 40 to the host (fake driver) and sends nothing without an assignment; an incoming Note On on ch 5/note 40 sets the tremolo ON; Registers shows an "Accessoires" section containing a tremolo toggle for every keyboard, including a keyboard without voices.
- [ ] **Step 2:** Run; expect FAIL.
- [ ] **Step 3:** Implement per Interfaces; reuse the voice/coupler assignment-feedback path with a non-protocol key (`AssignmentFeedback.send_state_feedback`).
- [ ] **Step 4:** Run suite; commit `feat: per-keyboard Tremolo control with MIDI assignment`.

### Task 8: Tremolo in Crescendo, Generals and combinations

**Files:**
- Modify: `organizer/models/organ_objects.py` (`CrescendoStage.tremolo_actions: dict[str, bool]`, `RegisterGeneral.tremolo_states: dict[str, bool]`, `CombinationPreset.tremolo_states: dict[str, bool]`), `organizer/models/serialization.py`, `organizer/services/organ_components/crescendo.py` (`add_crescendo_stage`, `set_crescendo_route` with `route_kind == "tremolo"` and `route_id` a keyboard id, `_sync_crescendo_routes`, `_apply_crescendo_transition`, `_crescendo_state_snapshot` callers), `organizer/services/organ_components/generals.py`, `organizer/services/organ_components/combinations.py` and `organizer/services/profile_store.py`/`profile_io.py`/`profile_validation.py` (slot records gain optional `tremolo_states` list of `{"keyboard_id", "state"}`; missing = empty), `organizer/ui/widgets/crescendo_matrix.py`, `organizer/ui/widgets/generals_matrix.py`, `organizer/ui/panels/combinations_panel.py` as needed
- Test: `tests/test_crescendo_matrix.py`, `tests/test_generals.py`, `tests/test_combinations.py`, `tests/test_profile_golden.py`, `tests/test_profiles.py`

**Interfaces:** Consumes: Task 3 cascade/copy (extend to tremolo rows), Task 7 `Tremolo` (`crescendo_enabled`, `general_enabled`). Tremolo behaves like a voice: Crescendo effective-state merge, silent/suppress handling under a General, exclusive Generals, overridden on combination recall; stored in slot files additively.

- [ ] **Step 1: Failing tests:** Crescendo stage tremolo row cascade and copy (same as voice example, abbreviated); stage actions drive `tremolo.crescendo_enabled` and the tremolo toggle updates; a General stores and applies `tremolo_states`, and selecting another General replaces it; a combination slot saves/recalls tremolo state and recall overrides Crescendo contribution; a slot file without `tremolo_states` loads; removing a keyboard drops its tremolo entries from stages, generals and presets; the Crescendo and Generals matrices have a Tremolo row per keyboard.
- [ ] **Step 2:** Run; expect FAIL.
- [ ] **Step 3:** Implement mirroring the voice paths in each manager; update `tests/test_profile_golden.py` goldens only if the serialized shape of existing fixtures changes (additive fields should not change them; if golden files differ, regenerate deliberately and review the diff).
- [ ] **Step 4:** Run full suite; commit `feat: Tremolo in Crescendo, Generals and combinations`.

### Task 9: Docs

**Files:** Modify `CLAUDE.md`, `README.md`.

- [ ] **Step 1:** Document Anches/Fonds switches, Tremolo, coupler order/defaults, Crescendo cascade and the keyboard-order fix in the sections that already describe cancelers, couplers and Crescendo.
- [ ] **Step 2:** Run `python -m pytest -q`; expect all pass. Commit `docs: Anches, Tremolo, coupler order, Crescendo cascade`.
