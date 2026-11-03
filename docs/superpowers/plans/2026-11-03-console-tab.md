# Console Tab Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement the "Console" performance tab: combination controls, steering strip, coupler grid, per-keyboard voice groups, crescendo/swell display.

**Architecture:** Qt-free logic (layout math, keyboard-order merge, combination controller) is unit-tested first; thin Qt widgets and a `ConsolePanel` mixin on `MainWindow` build on it. Only the visible tab refreshes; Console rebuilds its layout on tab show / resize / structural fingerprint change and otherwise updates indicators incrementally.

**Tech Stack:** Python 3.11+, PySide6, pytest (offscreen Qt, fakes in `tests/fakes.py`, no pytest-qt).

**Spec:** `docs/superpowers/specs/2026-11-03-console-tab-design.md`

## Global Constraints

- Voice/coupler buttons minimum **75 x 75 px**; contents scale down inside.
- Couplers: **max 10 per row**. Voice columns: **10–15 voices per column**; keyboard groups in **one row**; fallback when 75 x 75 cannot fit: scroll area (never clip/overlap).
- Indicator order per button: ReedActive, MixtureActive (unchecked placeholders), Crescendo, then one per General. **Read-only, no text.**
- No stylesheet; stable `objectName`s + dynamic properties for QSS.
- Tab count stays 8. Existing tests (incl. `tests/golden/profile_tree.json`) keep passing; profile field is optional, no version bump.
- Console never saves combinations (no Set mode on Console).
- Keyboard `<`/`>` is display-only order, per profile, disabled at ends.
- Facade rule: private names tests use stay on `MainWindow`/`OrganService`; new logic in component modules.
- TDD every task; commit after each task.

## Review Focus

- Zero voices / zero keyboards / zero Generals / zero couplers: Console shows empty panels without exceptions.
- One keyboard with 80 voices, or 6 keyboards with 1 voice each: layout fits or falls back to scroll, no division by zero.
- Persisted order references a deleted keyboard or omits a new keyboard: merge drops/appends correctly.
- A General is added/removed while Console is the active tab (via profile load): indicator rows rebuild with the right count.
- Voice present in several keyboards: toggling it in one group updates its button in every group.

## File Structure

- Create `organizer/ui/console_layout.py` — Qt-free: column split, size fit, order merge.
- Create `organizer/services/combination_controller.py` — Qt-free combination state/actions.
- Create `organizer/ui/widgets/console_toggle.py` — `ConsoleToggle`, `IndicatorRow`.
- Create `organizer/ui/panels/console_panel.py` — `ConsolePanel` mixin.
- Modify `ui/panels/combinations_panel.py`, `ui/main_window.py`, `models/organ_objects.py` + `models/serialization.py` + `services/profile_validation.py` (order field), README.
- Tests: `tests/test_console_layout.py`, `tests/test_combination_controller.py`, `tests/test_console_order_persistence.py`, `tests/test_console_tab.py`.

---

### Task 1: Layout math

**Files:** Create `organizer/ui/console_layout.py`; Test `tests/test_console_layout.py`

**Interfaces — Produces:**
- `MIN_TOGGLE = 75`, `MAX_COUPLERS_PER_ROW = 10`, `MIN_COLUMN = 10`, `MAX_COLUMN = 15`
- `column_height(voice_count: int) -> int` — rows per column in [10,15], choose the height in 10..15 that leaves the fewest empty slots in the last column (ties → larger height); e.g. 30 → 15, 20 → 10. Returns 0-safe (`voice_count==0 → MIN_COLUMN`).
- `coupler_columns(count: int) -> int` (≤10, balanced across rows).
- `@dataclass LayoutPlan: toggle_w: int, toggle_h: int, scroll: bool`
- `fit(width: int, height: int, group_voice_counts: list[int], coupler_count: int, fixed_height: int, gap: int) -> LayoutPlan` — largest square-ish toggle size such that couplers rows + tallest group column fit in `height - fixed_height` and all groups' columns fit in `width`; never below `MIN_TOGGLE`; `scroll=True` when even 75 does not fit.

- [ ] **Step 1:** Write failing tests: `test_column_height_bounds` (for n in 0..80: 10 ≤ result ≤ 15), `test_column_height_minimizes_empty_slots` (n=30 → 15, n=20 → 10), `test_coupler_columns_caps_at_10` (25 → ≤10), `test_fit_shrinks_to_fit_width`, `test_fit_never_below_min_and_sets_scroll` (6 groups × 80 voices on 400x800 → toggle 75, scroll True), `test_fit_zero_groups_no_error`.
- [ ] **Step 2:** Run `python -m pytest tests/test_console_layout.py -v` — expect FAIL (import).
- [ ] **Step 3:** Implement the functions above.
- [ ] **Step 4:** Run — expect PASS. **Step 5:** Commit `feat: console layout math`.

### Task 2: Keyboard display-order merge and persistence

**Files:** Modify `organizer/ui/console_layout.py` (add merge), `models/organ_objects.py` (`OrganState.console_keyboard_order: list[<OrganKeyboard.object_id type>]`, default empty), `models/serialization.py`, `services/profile_validation.py`, `services/organ_service.py` (+ component); Test `tests/test_console_order_persistence.py`

**Interfaces — Produces:**
- `merge_order(saved: list[str], keyboard_ids: list[str]) -> list[str]` — saved order minus unknown ids, then new ids appended in keyboard order.
- `OrganService.console_keyboard_order() -> list[str]` (merged with current keyboards) and `OrganService.move_console_keyboard(object_id: str, delta: int) -> None` (clamped, saves profile).

- [ ] **Step 1:** Failing tests: `test_merge_drops_unknown_and_appends_new`, `test_move_swaps_neighbors_and_clamps`, `test_order_roundtrips_through_profile_store` (create profile, move, reload via new `OrganService`, order preserved), `test_profile_without_field_loads_and_golden_unchanged` (existing `profile_tree.json` golden test still passes; absent/empty field is not emitted).
- [ ] **Step 2:** Run — FAIL. **Step 3:** Implement; serialize the field only when non-empty; validator tolerates absence. **Step 4:** Run these + `python -m pytest tests/test_profiles.py` — PASS. **Step 5:** Commit.

### Task 3: Shared combination controller

**Files:** Create `organizer/services/combination_controller.py`; Modify `ui/panels/combinations_panel.py` (delegate), `ui/main_window.py` (own one instance); Test `tests/test_combination_controller.py`

**Interfaces — Produces:** `class CombinationController(organ_service, apply_states_hook=None)` with
`number -> int`, `active -> int | None`, `adjust(delta: int, trigger: bool)`, `truncate(divisor: int)`, `digit(d: int, allow_save: bool)`, `trigger_digit(d: int)`, `trigger()`, `cancel()`, `reset()`, `mark_modified()`, `add_listener(cb: Callable[[], None])`. Behavior is a faithful move of `_adjust_combination`, `_truncate_combination` (10/100/1000/0), `_select_combination_digit`, `_select_and_trigger_combination_digit`, `_trigger_combination`, `_cancel_combinations`, `_reset_combinations`, clamp 0..9999, listeners notified after every change. `MainWindow._adjust_combination` etc. remain as thin delegates (private names preserved).

- [ ] **Step 1:** Failing tests with a real `OrganService` on `tmp_path`: `test_adjust_clamps_0_9999`, `test_truncate_divisors` (1234 → 1230/1200/1000/0), `test_digit_without_save_never_saves` (`allow_save=False` under set mode leaves stored combination unchanged), `test_trigger_sets_active_and_applies_states`, `test_mark_modified_clears_active`, `test_cancel_selects_zero_resets_and_triggers`, `test_listeners_notified`.
- [ ] **Step 2:** Run — FAIL. **Step 3:** Extract logic; Combinations panel delegates (set-mode checkbox passes `allow_save=set_mode`). **Step 4:** Run new tests plus `python -m pytest tests/test_combinations.py tests/test_main_window_smoke.py` — PASS. **Step 5:** Commit.

### Task 4: Render gating (only the active tab refreshes)

**Files:** Modify `ui/main_window.py` (`_render_all`, new `tab_widget.currentChanged` handler `_on_tab_changed`); Test `tests/test_console_tab.py`

**Interfaces — Produces:** `MainWindow._console_active() -> bool`; `_render_all()` splits into `_refresh_non_ui()` (at least `midi_service.refresh_engine_routes()`, plus any other non-widget side effects found by auditing the body, `main_window.py:306-329`) and `_render_widgets()`. While Console is current, `_render_all` runs only `_refresh_non_ui()` and marks `_widgets_stale = True`; `_on_tab_changed` renders widgets when leaving Console (if stale) and calls `_console_show()` when entering Console.

- [ ] **Step 1:** Failing tests (reuse the smoke-test fixture style): `test_render_all_skips_widgets_while_console_active` (stub `_render_voices`, count calls; `refresh_engine_routes` still called), `test_leaving_console_renders_stale_widgets`, `test_tab_count_still_8`.
- [ ] **Step 2:** Run — FAIL. **Step 3:** Implement. **Step 4:** Run `python -m pytest tests/test_console_tab.py tests/test_main_window_smoke.py` — PASS. **Step 5:** Commit.

### Task 5: Console toggle and indicator widgets

**Files:** Create `organizer/ui/widgets/console_toggle.py`; Test `tests/test_console_tab.py`

**Interfaces — Produces:**
- `class IndicatorRow(QWidget)`: `__init__(general_count: int)`; `set_states(reed: bool, mixture: bool, crescendo: bool, generals: list[bool])`. Read-only (`setEnabled(False)` or `WA_TransparentForMouseEvents`; must not emit user toggles), no text. Children `objectName`: `indicator-reed`, `indicator-mixture`, `indicator-crescendo`, `indicator-general-<i>`; property `kind`.
- `class ConsoleToggle(QWidget)`: `__init__(title: str, role: str, general_count: int)`, signal `clicked_toggle()`, `set_checked(bool)`, `indicators: IndicatorRow`, `set_scale(w: int, h: int)` (fonts/indicator sizes scale; min size 75x75 enforced). `objectName` `console-<role>`, dynamic property `role` ("voice"/"coupler") and `checked`. Whole widget is clickable; name centered.

- [ ] **Step 1:** Failing tests: `test_indicator_count_and_order` (2 generals → 5 indicator children in order reed, mixture, crescendo, g0, g1), `test_indicators_have_no_text`, `test_indicators_ignore_clicks` (simulate click, state unchanged), `test_toggle_click_emits_once`, `test_toggle_min_size_75`, `test_checked_property_updates`.
- [ ] **Step 2–4:** fail, implement, pass. **Step 5:** Commit.

### Task 6: ConsolePanel — static build

**Files:** Create `organizer/ui/panels/console_panel.py`; Modify `ui/main_window.py` (inherit mixin, fill `console_page`); Test `tests/test_console_tab.py`

**Interfaces — Consumes:** Tasks 1–5. **Produces:** `ConsolePanel` mixin: `_console_build()` (full rebuild; idempotent), `_console_show()` (rebuild + stores fingerprint), `_console_fingerprint() -> tuple`, `resizeEvent` hook calling `fit` and applying sizes. Sections top to bottom with `objectName`s: `console-profile-name`, `console-combinations`, `console-steering`, `console-couplers`, `console-voices` (groups `console-group-<keyboard id>` each with name label, `<`/`>` buttons calling `organ_service.move_console_keyboard` then rebuild, and column layout via `column_height`), `console-bottom` (Crescendo, Swells, General Swells: disabled `QSlider` showing value + two disabled checkboxes active/inverted; Crescendo slider range 0..stage count). Combination widgets are created from the shared `CombinationController` with the exact button set from the spec; Console digits use `allow_save=False`. Steering strip: first checkbox checked iff `active_general_id is None`, then one per General. Voice/coupler click → `set_voice_enabled` / `set_coupler` via `self._perform(...)` then `controller.mark_modified()` when effective state changed. Coupler label from `_coupler_label` (move to a shared helper importable by both panels). Scroll area wraps content only when `LayoutPlan.scroll`.

- [ ] **Step 1:** Failing tests: `test_console_builds_all_sections`, `test_profile_name_shown`, `test_coupler_grid_max_10_per_row` (14 couplers → 2 rows), `test_voice_group_columns` (30 voices in one keyboard → 2 columns of 15 or 3 of 10 per `column_height`), `test_group_order_buttons_reorder_display_only` (state.keyboards order unchanged; `<` disabled on first, `>` on last), `test_steering_strip_hand_vs_general`, `test_click_voice_toggles_model`, `test_empty_organ_builds` (Review Focus), `test_shared_voice_updates_all_groups` (Review Focus), `test_combination_buttons_present` (digits 0-9, T0-T9, ±10/100/1000, truncates, cancel, reset, trigger, +/-), `test_console_digit_never_saves`.
- [ ] **Step 2–4:** fail, implement, pass. **Step 5:** Commit.

### Task 7: Incremental refresh

**Files:** Modify `console_panel.py`, `ui/main_window.py` (`_control_state_changed`, `_assignment_message_received`, controller listener); Test `tests/test_console_tab.py`

**Interfaces — Produces:** `_console_refresh()` — if fingerprint changed → `_console_build()`, else update checked state, indicators (crescendo via `voice.crescendo_enabled`/`coupler.crescendo_enabled`, per General via `General.voice_states.get(id, False)` / `coupler_states.get(key, False)`), steering strip, combination number display, controller sliders/checkboxes. Called from the hooks above only when `_console_active()`; ignored otherwise.

- [ ] **Step 1:** Failing tests: `test_state_change_updates_button_without_rebuild` (widget identity preserved), `test_added_voice_triggers_rebuild`, `test_general_added_rebuilds_indicator_rows` (Review Focus), `test_refresh_ignored_when_console_inactive`, `test_combination_number_display_follows_controller`, `test_active_general_checks_steering_and_indicators`.
- [ ] **Step 2–4:** fail, implement, pass. **Step 5:** Commit.

### Task 8: Integration and docs

**Files:** Modify `README.md` (Console section), `CLAUDE.md` (architecture line for Console/controller/gating); Test full suite.

- [ ] **Step 1:** Add `test_console_end_to_end` to `tests/test_console_tab.py`: smoke-fixture profile, `tab_widget.setCurrentWidget(console_page)`, trigger a combination via the Console button, click a voice, assert model + widget state, switch away and back.
- [ ] **Step 2:** Run `python -m pytest` — all pass. **Step 3:** Update docs. **Step 4:** Commit `docs: describe Console tab`.
