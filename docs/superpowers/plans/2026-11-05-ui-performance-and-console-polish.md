# UI Performance Rebuild and Console/Voices/Generals Polish Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the Qt UI re-render only what changed (and only when visible), and ship three UI fixes (Voices indicators, Generals "Unavailable", Console tiles).

**Architecture:** A Qt-free dirty-panel tracker replaces blanket `_render_all()` calls; `MainWindow` renders per panel group and catches up hidden tabs on `_on_tab_changed`. The Crescendo matrix gets incremental stage add/remove with one widget per cell. UI polish items are small, test-first changes in their own modules.

**Tech Stack:** Python 3.13, PySide6, pytest (`QT_QPA_PLATFORM=offscreen`, fakes in `tests/fakes.py`).

**Spec:** `docs/superpowers/specs/2026-11-05-ui-performance-and-console-polish-design.md`

## Process (user requirement: SDD + TDD)

- **SDD:** the spec above is approved before any code; each task below is executed by a fresh subagent and gated by an independent review before the next task starts (superpowers:subagent-driven-development). Any deviation from the spec goes back to the spec first.
- **TDD, every task:** write the failing test, run it and see it fail for the stated reason, implement minimally, run it green, run `python -m pytest`, commit. No production change without a failing test first. Perf work is tested by **counting work** (widgets built, panel renders), never by wall time.
- Commit trailer (per repo convention): `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`.

## Global Constraints

- `midi/` stays Qt-free; new pure logic lives in Qt-free modules (`organizer/ui/render_scope.py`, `organizer/ui/console_layout.py`).
- No hardcoded colors; use `current_theme_manager().color(role)` and add roles to **all** themes in `organizer/themes/*/colors.json` (graphite, midnight, light).
- No `QMessageBox`/`QInputDialog`/beeps (`tests/test_dialogs.py` scans source).
- Facades keep private names that tests use (`MainWindow._render_all`, `_voice_toggles`, ...); logic in panel mixins/components.
- Console minimum tile: 90x60 px, ratio 3:2 (`height = round(width * 2 / 3)`), width floor `max(90, indicator_min_width(general_count))`.
- Octave couplers: Super (`octave_shift == 12`) lightest, plain middle, Sub (`-12`) darkest, grayscale.

## Review Focus

- Console active, then an action in another panel's data: nothing renders, tab switch renders it exactly once (tested in Task 3).
- Profile load / create / delete / import must still refresh every panel and engine routes (Task 4).
- Removing a stage: remaining columns keep correct `stage_id` bindings (Task 5).
- Zero keyboards / zero voices / zero stages / zero generals do not raise in any new code path (Tasks 3-5, 8).
- Very narrow and very wide Console windows: tiles never below 90x60, scroll appears instead of clipping; 1 coupler and 60 couplers both lay out (Task 9).

## File Structure

- Create `organizer/ui/render_scope.py` - `Panel` enum, `PANEL_TAB_KEYS`, `DirtyTracker` (pure).
- Create `tools/profile_render.py` - repeatable benchmark (from the scratchpad prototype); reports ms per render.
- Modify `organizer/ui/main_window.py` - `_refresh(*panels)`, `_render_panel`, tab catch-up; `_render_all` = refresh all.
- Modify `organizer/ui/panels/*.py` - call sites use `_refresh(...)`.
- Modify `organizer/ui/widgets/crescendo_matrix.py` - incremental columns, one widget per cell.
- Modify `organizer/ui/window_chrome.py` - drop app-wide Python filter.
- Modify `organizer/ui/panels/voices_panel.py`, `main_window.py` - remove indicators/registries.
- Modify `organizer/ui/panels/generals_panel.py` - availability predicate.
- Modify `organizer/ui/console_layout.py`, `widgets/console_toggle.py`, `panels/console_panel.py`, `themes/*/colors.json` - tiles.

---

### Task 1: Benchmark harness and baseline counters

**Files:**
- Create: `tools/profile_render.py`, `tests/test_render_counters.py`
- Modify: `organizer/ui/main_window.py` (counter only)

**Interfaces:**
- Produces: `MainWindow.render_stats: dict[str, int]` - counts per panel name of completed renders, key `"all"` for `_render_widgets` runs; `MainWindow.reset_render_stats() -> None`.

- [ ] **Step 1:** Write failing test `test_render_all_counts_every_panel_once` (build window like `tests/test_main_window_smoke.py`, `reset_render_stats()`, `_render_all()`, assert `render_stats["all"] == 1`).
- [ ] **Step 2:** Run `python -m pytest tests/test_render_counters.py -v`; expect FAIL (`AttributeError: render_stats`).
- [ ] **Step 3:** Add `render_stats` / `reset_render_stats` to `MainWindow`, incremented in `_render_widgets`.
- [ ] **Step 4:** Port the scratchpad profiler to `tools/profile_render.py` (4 keyboards x 40 voices, themed via `install_theme`, 12 stages; prints ms per `_render_all` and a `tottime` top-14). Run it and record the baseline numbers in the commit message.
- [ ] **Step 5:** Run tests green; commit `test: render counters and profile_render benchmark`.

### Task 2: Dirty-panel tracker (pure logic)

**Files:**
- Create: `organizer/ui/render_scope.py`, `tests/test_render_scope.py`

**Interfaces:**
- Produces: `class Panel(Enum)`: `KEYBOARDS, CONTROLLERS, GENERALS, VOICES, COMBINATIONS, PROFILES`. `PANEL_TAB_KEYS: dict[Panel, str]` mapping each panel to its tab key (derive the tab titles from `MainWindow` tab construction). `class DirtyTracker`: `mark(*panels: Panel) -> None`, `mark_all() -> None`, `take_for_tab(tab_key: str) -> set[Panel]` (returns and clears the dirty panels that live on that tab), `is_dirty(panel: Panel) -> bool`.

- [ ] **Step 1:** Write failing tests: `test_mark_then_take_returns_only_panels_of_that_tab`, `test_take_clears_dirty`, `test_mark_all_marks_every_panel`, `test_hidden_tab_panel_stays_dirty_until_its_tab_is_taken`, `test_take_on_clean_tab_returns_empty`.
- [ ] **Step 2:** Run; expect FAIL (module missing).
- [ ] **Step 3:** Implement the module.
- [ ] **Step 4:** Run green; commit `feat: dirty panel tracker`.

### Task 3: Per-panel rendering in MainWindow

**Files:**
- Modify: `organizer/ui/main_window.py` (`_render_widgets`:360, `_render_all`:351, `_on_tab_changed`:344), `tests/test_render_counters.py`

**Interfaces:**
- Consumes: Task 2 `Panel`, `DirtyTracker`; Task 1 counters.
- Produces: `MainWindow._refresh(*panels: Panel) -> None` - marks panels dirty, runs `_refresh_non_ui()`, renders the dirty panels on the **current tab** now, leaves others dirty; Console current -> `_console_refresh()` only. `MainWindow._render_panel(panel: Panel) -> None` - clears only that panel's layouts and registries, then runs its render methods. `_render_all()` stays and means `_refresh(*Panel)`; it is reserved for profile load/create/delete/import.

- [ ] **Step 1:** Write failing tests in `tests/test_render_counters.py`: (a) `test_refresh_voices_does_not_rebuild_keyboards` (keep a reference to a keyboards-panel widget; after `_refresh(Panel.VOICES)` it is still the same, not deleted); (b) `test_hidden_panel_renders_once_when_tab_shown` (select Console; `_refresh(Panel.VOICES)` -> no voices render; `tab_widget.setCurrentIndex(voices)` -> `render_stats["VOICES"] == 1`; switch away and back -> still 1); (c) `test_refresh_runs_engine_routes_even_when_hidden` (spy on `midi_service.refresh_engine_routes`); (d) zero-keyboards instrument refresh of every panel does not raise.
- [ ] **Step 2:** Run; expect FAIL.
- [ ] **Step 3:** Split `_render_widgets` into per-panel `_render_panel` (which layouts + which `_*_toggles` registries each panel owns - read the current clear list at `main_window.py:361-378`; the Crescendo config/matrix rendered inside `_render_controllers` belongs to `CONTROLLERS`), implement `_refresh`, make `_on_tab_changed` render `take_for_tab(current)`.
- [ ] **Step 4:** Run `python -m pytest`; existing smoke test must pass unchanged.
- [ ] **Step 5:** Commit `feat: per-panel refresh with deferred hidden tabs`.

### Task 4: Migrate the 47 `_render_all()` call sites

**Files:**
- Modify: `organizer/ui/panels/{keyboards,controllers,crescendo,generals,voices,combinations,profiles}_panel.py`, `organizer/ui/main_window.py`
- Test: `tests/test_refresh_scopes.py`

**Interfaces:**
- Consumes: Task 3 `_refresh`.

- [ ] **Step 1:** Write a table-driven failing test `test_user_action_refreshes_only_expected_panels`: for each user action (add/remove keyboard, assign controller to keyboard, add/remove voice, edit voice, add/remove General, rename General, add/remove/load crescendo config, add/remove stage, create/load combination config) run it through the window method, then assert `render_stats` equals the expected panel set (e.g. `_change_keyboard_controller` -> `{KEYBOARDS}` only; `_add_crescendo_stage` -> `{CONTROLLERS}` only, never VOICES/GENERALS). Derive each expected set by reading which panels display the changed data; include a comment per row why. Profile create/load/delete/import expect all panels.
- [ ] **Step 2:** Run; expect FAIL on every row that still calls `_render_all`.
- [ ] **Step 3:** Replace each `_render_all()` with `_refresh(<minimal panels>)` (file list above shows 47 sites; leave `_render_all` only in profile paths).
- [ ] **Step 4:** Run `python -m pytest`; run `tools/profile_render.py` and put before/after into the commit message.
- [ ] **Step 5:** Commit `perf: refresh only affected panels`.

### Task 5: Incremental Crescendo matrix with one widget per cell

**Files:**
- Modify: `organizer/ui/widgets/crescendo_matrix.py` (`render`:54), `organizer/ui/panels/crescendo_panel.py` (`_add_crescendo_stage`:111, `_remove_crescendo_stage`:184)
- Test: `tests/test_crescendo_matrix.py`

**Interfaces:**
- Produces: `CrescendoMatrix.append_stage(stage: CrescendoStage) -> None`, `CrescendoMatrix.remove_stage(stage_id: str) -> None`. Both reuse the row specs from the last `render()`. A cell is a single `QCheckBox` placed directly in the grid (no wrapper `QWidget`/layout), fixed size `_STAGE_WIDTH x _ROUTE_HEIGHT`, still emitting `routing_changed(stage_id, kind, identifier, state)`.

- [ ] **Step 1:** Write failing tests with a counting spy on `QCheckBox` construction (patch the name in the module): `test_append_stage_builds_one_checkbox_per_route_row` (constructed == route_row_count, not rows x stages); `test_append_stage_keeps_existing_cells` (identity of an old column's checkbox unchanged); `test_remove_stage_drops_only_that_column_and_renumbers_headers` (headers read 0..n-1, remaining checkboxes still emit the right `stage_id`); `test_no_stages_shows_empty_label_and_append_replaces_it`; `test_render_with_no_rows_and_stages_does_not_raise`.
- [ ] **Step 2:** Run; expect FAIL.
- [ ] **Step 3:** Implement: `render()` builds columns via the same private `_build_column(stage, column)` that `append_stage` uses; `remove_stage` deletes that column's widgets and re-indexes remaining grid columns and header numbers; recompute `matrix_content.setFixedWidth`. `_add_crescendo_stage`/`_remove_crescendo_stage` call these instead of `_refresh`, falling back to `_refresh(Panel.CONTROLLERS)` only when the matrix does not exist yet.
- [ ] **Step 4:** Run `python -m pytest`; run `tools/profile_render.py`, expect add-stage at 12 stages dominated by the model call, not widget work.
- [ ] **Step 5:** Commit `perf: incremental crescendo stages`.

### Task 6: Remove the app-wide Python event filter

**Files:**
- Modify: `organizer/ui/window_chrome.py` (`eventFilter`:133, `_filter`:142, edge resize)
- Test: existing `tests/test_window_chrome_and_preferences.py` plus new `test_chrome_filter_not_called_for_child_events`

- [ ] **Step 1:** Write failing test: with a spy on `WindowChrome.eventFilter`, send 1000 `MouseMove` events to a deep child widget; assert the filter is called 0 times for that child (it must only see `window` and `menubar`). Keep the existing edge-resize tests as the behavior guard.
- [ ] **Step 2:** Run; expect FAIL (filter is installed on the `QApplication`).
- [ ] **Step 3:** Install the filter on the window and menu bar only; implement edge resize with a hit-test on the window's own margin (outer margin of the frameless layout) so child widgets need not be filtered. If edge hit-testing cannot work without app-wide events, fall back to installing the app-wide filter only while a mouse button is down; either way the test above must hold during a render.
- [ ] **Step 4:** Run `python -m pytest`; run profiler, expect the `_filter` row gone from the top-14.
- [ ] **Step 5:** Commit `perf: scope window chrome event filter`.

### Task 7: Voices screen - remove read-only indicators

**Files:**
- Modify: `organizer/ui/panels/voices_panel.py` (`_voice_row`:75, `_sync_cancelers`:165, `_sync_voice_toggles`:309), `organizer/ui/main_window.py` (:72-75 registries, :371-374 clears, :424/:459 syncs), `organizer/ui/panels/{combinations,crescendo}_panel.py` (`_sync_voice_toggles` callers)
- Test: `tests/test_cancelers_ui.py` (update :65-83), new `tests/test_voices_panel.py`

- [ ] **Step 1:** Write failing tests: `test_voice_row_has_only_toggle_edit_remove` (row's `QCheckBox` count == 1, buttons == {"Edit", "Remove"}; no widget with text "Crescendo"/"General"/"Reed cancelled"/"Mixture cancelled" for voices of every type); `test_cancellation_still_silences_voice_in_model_and_console` (a canceler engaged -> `voice.is_enabled` False and the Console toggle shows Reed/Mixture lamp). Update `tests/test_cancelers_ui.py` to assert cancellation through the model/Console instead of `_reed_cancelled_toggles`.
- [ ] **Step 2:** Run; expect FAIL.
- [ ] **Step 3:** Delete the four indicator widgets and the registries `_crescendo_voice_toggles`, `_general_voice_toggles`, `_reed_cancelled_toggles`, `_mixture_cancelled_toggles`; keep `_voice_toggles` (the user toggle). Reduce `_sync_voice_toggles(voice_id)` to the user toggle (keep the method name: `tests/test_organ_service.py:490,605` stub it). `_sync_cancelers` iterates all voices with a user toggle instead of the removed registries.
- [ ] **Step 4:** Run `python -m pytest`.
- [ ] **Step 5:** Commit `feat: remove read-only voice indicators`.

### Task 8: Generals "(Unavailable)" on every register

**Files:**
- Modify: `organizer/ui/panels/generals_panel.py` (:25-49)
- Test: `tests/test_generals_availability.py`

**Interfaces:**
- Produces: module-level pure helper `unavailable_register_ids(state, host_available: bool, device_output_connected: Callable[[str], bool]) -> tuple[set[int], set[tuple[str,str,int]]]` in `generals_panel.py` (or a Qt-free sibling module); `GeneralsPanel._render_generals` uses it.

- [ ] **Step 1:** Write failing tests that reproduce the bug first: a state with keyboards whose `device_id` has no connected output and a reachable host -> expected `unavailable == set()` (today every voice id is returned). Then: voice assigned to no keyboard -> unavailable; coupler with a missing keyboard -> unavailable; host down (`virtual_midi_error` set) -> everything unavailable. Add one `GeneralsMatrix` test: label text has no suffix when the set is empty.
- [ ] **Step 2:** Run; expect FAIL on the first test (this also confirms the spec's diagnosis; if it does not fail, stop and re-diagnose before changing anything).
- [ ] **Step 3:** Implement the helper: availability = assigned to a keyboard / both coupler keyboards exist, and host path up (`not midi_service.driver.virtual_midi_error`; expose a `MidiService.host_available() -> bool` facade method if the driver is not reachable from the UI). Do not consult the keyboard device's physical OUT.
- [ ] **Step 4:** Run `python -m pytest`.
- [ ] **Step 5:** Commit `fix: stop marking every General register unavailable`.

### Task 9: Console tiles - 3:2 rectangles, octave grays, unlimited per row

**Files:**
- Modify: `organizer/ui/console_layout.py` (:9-11, `coupler_rows/columns`:40-47, `fit`:86, `LayoutPlan`:51), `organizer/ui/widgets/console_toggle.py` (`ON_ROLES`:31, `ConsoleToggle`:173-268), `organizer/ui/panels/console_panel.py` (:172, :309-337, :546), `organizer/themes/{graphite,midnight,light}/colors.json`
- Test: `tests/test_console_layout.py` (update), `tests/test_console_tab.py`, `tests/test_theming.py`

**Interfaces:**
- Produces: `console_layout.MIN_TOGGLE_W = 90`, `MIN_TOGGLE_H = 60`, `toggle_height(width: int) -> int` (`round(width * 2 / 3)`); `MAX_COUPLERS_PER_ROW` and `coupler_rows/coupler_columns` removed; `fit(...)` returns `LayoutPlan(toggle_w, toggle_h, scroll, columns, coupler_columns)` where couplers fill as many columns as fit at tile width `w`. Variants `"coupler-super"`, `"coupler"`, `"coupler-sub"` in `ON_ROLES` mapping to new theme roles `toggle_on_coupler_super` (lightest), `toggle_on_coupler` (middle), `toggle_on_coupler_sub` (darkest) in every theme. `ConsoleToggle.set_scale(width, height)` keeps the 3:2 ratio.

- [ ] **Step 1:** Write failing tests: `test_toggle_height_is_two_thirds_of_width`; `test_fit_never_below_90x60_and_scrolls` (tiny window); `test_fit_plan_height_matches_ratio`; `test_couplers_have_no_per_row_cap` (60 couplers in a very wide window -> `coupler_columns == 60`'s fit, e.g. width for 40 tiles gives 40 columns); `test_min_width_still_grows_with_generals`; `test_octave_variants_map_to_distinct_grayscale_roles` (for every theme: lightness(super) > lightness(plain) > lightness(sub), saturation ~0); `test_theme_defines_coupler_roles` in `tests/test_theming.py`; Console tab test: a Super coupler toggle has variant `"coupler-super"` and Sub `"coupler-sub"`, plain `"coupler"`.
- [ ] **Step 2:** Run; expect FAIL.
- [ ] **Step 3:** Implement: replace `MIN_TOGGLE`/`MAX_TOGGLE` usages (`console_panel.py:172,546`, `console_toggle.py:202,258`) with width/height constants (max width stays 150); `fit` searches width from max down to the floor, requiring rows of couplers and voices to fit the height at `toggle_height(w)`; pass the variant from `coupler.octave_shift` in `_console_build_couplers` and lay couplers out with `plan.coupler_columns`; add color roles to the three `colors.json` files (grayscale hex, ordered).
- [ ] **Step 4:** Run `python -m pytest`; open the app offscreen smoke (`tests/test_main_window_smoke.py`) green; update `docs/ui-theming.md` role list.
- [ ] **Step 5:** Commit `feat: 3:2 console tiles with octave coupler shades`.

### Task 10: Re-measure and document

**Files:**
- Modify: `CLAUDE.md` (Architecture: render scope + incremental matrix + new console constants), `docs/ui-theming.md`

- [ ] **Step 1:** Run `tools/profile_render.py`; record before/after (render all, add stage at 12 stages, Console tab refresh) in the commit message and report whether the targets in the spec are met. If add-stage at 12 stages still exceeds 150 ms, open a follow-up spec (custom-painted matrix) instead of extending this plan.
- [ ] **Step 2:** Update `CLAUDE.md` (a `render_scope` paragraph; Console tile ratio/min size; new theme roles).
- [ ] **Step 3:** Run `python -m pytest` fully; commit `docs: render scope and console tile notes`.

---

## Self-review notes

- Spec coverage: goals 1-3 -> Tasks 1-6, goal 4 -> Task 7, goal 5 -> Task 8, goal 6 -> Task 9, success criteria -> Tasks 1 and 10.
- Order: Tasks 2-4 must precede 5; 7 and 8 are independent of the perf tasks and may run in parallel with them (different files, except `main_window.py` registries touched by Task 7 and Task 3 - run Task 7 after Task 3).
- Names used across tasks: `Panel`, `DirtyTracker`, `_refresh`, `_render_panel`, `render_stats`, `append_stage`, `remove_stage` - consistent.
