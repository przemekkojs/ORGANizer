# Visual Polish and Concert Mode Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Polish the Qt UI (chevrons, wheel safety, compact panels, Crescendo layout, tab order), add a level meter and a concert mode, and fix the Combination +/- MIDI loop.

**Architecture:** Three batches in order: (1) style and shared widgets, (2) panel layout and Crescendo, (3) Console, master area and the one Rust change (output peak, `API_VERSION` 5 -> 6). Everything follows the existing facade/mixin pattern: logic in panel modules, private names stay on `MainWindow`.

**Tech Stack:** Python 3.11+, PySide6, pytest (offscreen Qt via `tests/qt_support.py`), Rust/PyO3 crate `native/organ_engine` (`python tools/build_engine.py`).

**Spec:** `docs/superpowers/specs/2026-12-20-visual-polish-design.md`

## Global Constraints

- Colours only via theme roles (`current_theme_manager().color(role)` / `{{role}}` in QSS); never hardcode. A new role must exist in every `organizer/themes/*/*.json`.
- No `QMessageBox`/`QInputDialog`/beeps (`tests/test_dialogs.py` scans the source).
- `organizer` never imports numpy or `organ_engine`; `sound` stays Qt-free.
- `WindowChrome` filters events of the window and menu bar only, never the `QApplication`. No app-wide event filters.
- Tests use private names on `MainWindow`/`OrganService`/`MidiService`; keep them there. Object names of existing widgets stay.
- Re-render through `_refresh(*panels)` with the right `Panel`s; `_render_all` only for profile load/create/delete/import.
- A Rust boundary change bumps `API_VERSION` (`native/organ_engine/src/py.rs`) and `REQUIRED_API_VERSION` (`sound/native.py`) together (5 -> 6), then `python tools/build_engine.py` (a stale build fails `test_installed_build_matches_sources`).
- Commit steps: stage only the files the task names. The working tree already has an unrelated modified `organizer/ui/dialogs/sample_load_dialog.py`; never stage it. Work on a new branch `ui/visual-polish` cut from the current HEAD.

## Review Focus

1. Crescendo with no MIDI device (or no MIDI devices at all): panel renders and edits; no `""` reaches the MIDI/channel/endpoint sets, the engine routes, or a device scan; existing profiles that lack a Crescendo load with one.
2. Concert mode: Esc with a combo popup or dialog open must not exit; closing the window, switching theme, or a profile reload while in concert mode must leave a consistent window (chrome buttons, tab bar, menu entries restored on exit).
3. Level meter with the engine off / stream closed / limiter lamp stuck: meter reads 0 and lamp off when `SoundService.status != "running"`.
4. Wheel over a *focused* combo or spin box must still scroll the page and never change the value.
5. Combination +/- from MIDI when the pulse's Note On is mirrored back by the device or Hauptwerk: one Note On steps exactly once; no repeat.
6. Theme switch: chevron colour follows the theme (cached files are per theme and colour), stripes legible in every theme.
7. Performance: `python -m tools.profile_render` (160 voices / 12 stages) must not regress noticeably with row stripes and the split Crescendo scroll areas.

---

## Batch 1 - style and shared widgets

### Task 1: Combo box chevron

**Files:**
- Create: `organizer/assets/icons/arrow-down.svg` (24x24 chevron, same style as `arrow-right.svg`: stroke `currentColor`, path `M5 9l7 7 7-7`)
- Modify: `organizer/ui/theming/manager.py` (mapping extension), `organizer/ui/theming/stylesheet.py` (no change if the mapping carries it), `organizer/styles/components/inputs.qss:40-46`
- Test: `tests/test_theming.py`

**Interfaces:**
- Produces: placeholder `{{arrow_down_url}}` in QSS, an absolute forward-slash path to a PNG of `arrow-down` tinted with the `text_secondary` role, rendered through `IconProvider.pixmap` into a per-theme folder under the system temp dir and re-rendered on `set_theme`. `ThemeManager.arrow_down_path() -> Path`.

- [ ] **Step 1: Write failing tests** in `tests/test_theming.py`: `test_stylesheet_uses_arrow_image_not_border_triangle` (stylesheet text contains `QComboBox::down-arrow` with `image: url(` and not `border-top: 5px solid`), `test_arrow_down_file_exists_and_follows_theme` (file exists; after `set_theme` to another theme the path exists and its pixel colour differs when the themes' `text_secondary` differ).
- [ ] **Step 2: Run** `python -m pytest tests/test_theming.py -k arrow -q` — expect FAIL.
- [ ] **Step 3: Implement** `ThemeManager.arrow_down_path()` and add `arrow_down_url` to the mapping used by `build_stylesheet` (the manager adds it after `theme_mapping(theme)`; the pure `theme_mapping` stays file-free). Replace the border-triangle rule in `inputs.qss` with `image: url({{arrow_down_url}}); width: 12px; height: 12px;`. Spin box arrows stay as they are.
- [ ] **Step 4: Run** `python -m pytest tests/test_theming.py tests/test_theme_integration.py -q` — expect PASS. Then run the app once offscreen (`python -m tools.profile_render`) to confirm no stylesheet warning.
- [ ] **Step 5: Commit** `feat(ui): chevron arrow on combo boxes`.

### Task 2: Wheel-safe inputs

**Files:**
- Create: `organizer/ui/widgets/safe_inputs.py`
- Modify: every construction site of `QComboBox(`, `QSpinBox(`, `QDoubleSpinBox(` under `organizer/` (26 sites: `add_controller_dialog.py`, `add_keyboard_dialog.py`, `import_preview_dialog.py` x2, `message_dialogs.py`, `midi_devices_dialog.py`, `preferences_dialog.py` x3, `sample_voice_dialog.py` x2, `synth_params_dialog.py`, `voice_dialog.py`, `main_window.py`, `combinations_panel.py`, `controllers_panel.py`, `crescendo_panel.py`, `engine_panel.py` x8, `keyboards_panel.py`), and `organizer/ui/widgets/device_combo.py` (`DeviceComboBox` subclasses `SafeComboBox`)
- Test: `tests/test_safe_inputs.py`

**Interfaces:**
- Produces: `class SafeComboBox(QComboBox)`, `class SafeSpinBox(QSpinBox)`, `class SafeDoubleSpinBox(QDoubleSpinBox)`; each overrides `wheelEvent(self, event: QWheelEvent) -> None` to `event.ignore()` always.

- [ ] **Step 1: Write failing tests**: `test_combo_ignores_wheel_even_when_focused` (send a `QWheelEvent` to a focused combo with 3 items; `currentIndex` unchanged and `event.isAccepted()` is False), the same for both spin boxes (value unchanged), `test_wheel_reaches_parent_scroll_area` (combo inside a `QScrollArea`, scroll bar value grows after the wheel event is delivered to the combo), and `test_no_raw_inputs_in_source` (scan `organizer/**/*.py` for `\bQComboBox\(|\bQSpinBox\(|\bQDoubleSpinBox\(` outside `safe_inputs.py`, like the scan in `tests/test_dialogs.py`).
- [ ] **Step 2: Run** `python -m pytest tests/test_safe_inputs.py -q` — expect FAIL.
- [ ] **Step 3: Implement** the three classes and swap every site (imports updated; behaviour otherwise identical).
- [ ] **Step 4: Run** `python -m pytest -q` (whole suite; many tests construct these panels) — expect PASS.
- [ ] **Step 5: Commit** `feat(ui): combo and spin boxes ignore the mouse wheel`.

### Task 3: Spin box text margin matches combo boxes

**Files:**
- Modify: `organizer/styles/components/inputs.qss`
- Test: `tests/test_theming.py`

- [ ] **Step 1: Write failing test** `test_spinbox_text_starts_where_combo_text_starts`: with the app stylesheet applied, a `QSpinBox` and a `QComboBox` of equal width: `style().subControlRect(CC_SpinBox, opt, SC_SpinBoxEditField, w).left()` equals `subControlRect(CC_ComboBox, opt, SC_ComboBoxEditField, w).left()`.
- [ ] **Step 2: Run** `python -m pytest tests/test_theming.py -k spinbox_text -q` — expect FAIL.
- [ ] **Step 3: Implement**: add `QAbstractSpinBox { padding-left: ...px; }` (and `QLineEdit` if needed) so the edit fields align; pick the value that makes the test pass, keeping hover/focus rules.
- [ ] **Step 4: Run** the test and `python -m pytest tests/test_theming.py -q` — PASS. Check the Engine tab visually (`mcp__Claude_Browser__*` is not usable for Qt; use `python -m tools.profile_render`-style offscreen `QWidget.grab()` to PNG into the scratchpad and read it).
- [ ] **Step 5: Commit** `fix(ui): align spin box text with combo box text`.

### Task 4: Alternating row stripes in the Generals and Crescendo matrices

**Files:**
- Modify: `organizer/themes/*/*.json` (add colour role `row_stripe`, a subtle step from `surface`, in every theme), `organizer/styles/components/tables.qss` (rule `*[stripe="odd"] { background-color: {{row_stripe}}; }`), `organizer/ui/widgets/crescendo_matrix.py`, `organizer/ui/widgets/generals_matrix.py`
- Test: `tests/test_theming.py`, `tests/test_crescendo_matrix.py`, `tests/test_generals.py`

**Interfaces:**
- Produces: dynamic property `stripe` = `"odd"`/`"even"` on every widget of a route row (label, divider, cells) in both matrices; section rows get no stripe; the counter counts route rows only.

- [ ] **Step 1: Write failing tests**: every theme defines `row_stripe` (extend the existing role-completeness test); in `CrescendoMatrix` the first, second, third route row labels and cells have stripes odd/even/odd, and a section row has none; same for `GeneralsMatrix`.
- [ ] **Step 2: Run** the three test files with `-k stripe` — FAIL.
- [ ] **Step 3: Implement** role + QSS + property assignment in `_build_column` / `render` (and for rows added incrementally by `append_stage`, the same property per cell). Contrast must stay subtle in light and dark themes.
- [ ] **Step 4: Run** `python -m pytest tests/test_theming.py tests/test_crescendo_matrix.py tests/test_generals.py -q` — PASS.
- [ ] **Step 5: Commit** `feat(ui): alternating row colours in Crescendo and Generals matrices`.

---

## Batch 2 - panel layout and Crescendo

### Task 5: Compact controller cards (Swells, Crescendo, General Swell)

**Files:**
- Modify: `organizer/ui/panels/controllers_panel.py:140-196` (`_controller_card`)
- Test: `tests/test_keyboard_swell_ui.py` (or a new `tests/test_controller_cards.py`)

**Interfaces:**
- Produces on each card (kinds other than Combinations): one row `MIDI device [combo] CC [spin]` (spin object name `controller-cc`) and one row of three checkboxes with texts `Send OUT`, `Invert MIDI Value`, `Host confirmation` (object names `controller-active`, `controller-inverted`, `controller-host-confirms`). The same model fields and `_update_controller` calls as today; the `Active` box keeps its `_make_midi_assignable` registration. Combinations cards keep only the device row.

- [ ] **Step 1: Write failing tests**: for a Swell card, device combo and `controller-cc` share one parent layout row (same `geometry().y()` band after `show`/`resize`); the three checkboxes exist with the texts above and toggling each calls `organ_service.update_controller` with `active` / `inverted` / `host_confirms`.
- [ ] **Step 2: Run** them — FAIL.
- [ ] **Step 3: Implement** with `QHBoxLayout` rows replacing the `QFormLayout` rows (labels `MIDI device`, `CC`).
- [ ] **Step 4: Run** `python -m pytest tests/test_keyboard_swell_ui.py tests/test_midi_assignments.py tests/test_refresh_scopes.py -q` plus the new tests — PASS.
- [ ] **Step 5: Commit** `feat(ui): compact controller cards`.

### Task 6: Keyboards card in one row; coupler grid cleanup

**Files:**
- Modify: `organizer/ui/panels/keyboards_panel.py:75-100` (device + swell row) and `:107-156`, `:313-329` (`_render_couplers`, `_sync_coupler_toggles`), `organizer/ui/main_window.py` (initialisation of `_crescendo_coupler_toggles` / `_general_coupler_toggles`), plus other readers found by `grep -rn "_crescendo_coupler_toggles\|_general_coupler_toggles" organizer tests`
- Test: `tests/test_keyboard_swell_ui.py`, `tests/test_cancelers_ui.py` (whatever currently asserts those boxes)

**Interfaces:**
- Produces: one row `Assigned MIDI device [combo]  Swell (Console header) [combo `keyboard-swell`]` per keyboard card; coupler rows contain only the user toggle (no `Crescendo`/`General` read-only boxes, and no registries for them).

- [ ] **Step 1: Write failing tests**: device combo and `keyboard-swell` combo share a row; a coupler group has exactly one `QCheckBox` per coupler; `MainWindow` has no `_crescendo_coupler_toggles`/`_general_coupler_toggles` attributes. Update existing tests that asserted the removed boxes.
- [ ] **Step 2: Run** `python -m pytest tests/test_keyboard_swell_ui.py -q` — FAIL.
- [ ] **Step 3: Implement**; delete the two registries and their sync loops (`_sync_coupler_toggles` then syncs only the user toggle).
- [ ] **Step 4: Run** `python -m pytest -q` — PASS (the suite touches many of these call sites).
- [ ] **Step 5: Commit** `feat(ui): one-row keyboard cards, drop read-only coupler boxes`.

### Task 7: Crescendo always exists, needs no MIDI device, and has no "Add" button

**Files:**
- Modify: `organizer/models/organ_objects.py` (`OrganState.ensure_crescendo()`, called next to `ensure_tremolos()` at load, ~line 668, and wherever a new/empty/imported/legacy-migrated profile state is built), `organizer/services/organ_components/controllers.py:25-38,60-66,116-119` (Crescendo may have `device_id == ""`; `remove_controller("Crescendo", ...)` refuses), `organizer/services/midi_components/channels.py:91-92` and `endpoints.py:330-331` (add the Crescendo device only if `is_assigned(...)`), `organizer/services/midi_components/engine_adapter.py:163,191` and `organizer/services/organ_components/midi_assignments.py:102,155,202` (verify an unassigned Crescendo is never routed or sent to), `organizer/ui/main_window.py:171-173` (Crescendo `_make_section` without add callback), `organizer/ui/panels/controllers_panel.py` (`_render_crescendo`, `_controller_card`, the `crescendo_add` enable line ~71)
- Test: `tests/test_unassigned_devices.py`, `tests/test_profiles.py`, `tests/test_profile_golden.py`, `tests/test_organ_service.py`

**Interfaces:**
- Produces: `OrganState.ensure_crescendo() -> None` creates `ControllerObject(new_id(), "Crescendo", "", 11)` when `crescendo is None` (idempotent; never replaces an existing one). After profile load/create/import the state always has a Crescendo, so the Crescendo tab shows the whole panel at once (card, configurations, matrix). The card's device combo shows the placeholder `"(no device)"` (already how `DeviceComboBox` renders an unassigned id) and, when no MIDI devices exist at all, the combo is empty with that placeholder; choosing "(no device)" again is allowed for Crescendo. The slider and stages work without a device; the MIDI-side sets never contain `""`. The card has no `Remove` button for Crescendo (`Rename` stays). No `Add Crescendo` button (`"Crescendo" not in window._add_buttons`).
- Combinations keep requiring a device; Swells and General Swells are unchanged.

- [ ] **Step 1: Write failing tests**: `ensure_crescendo` creates one and is idempotent; loading a profile file without a Crescendo yields a state with an unassigned one and does not rewrite the file until the next normal save (check `tests/test_profile_golden.py` still matches for files that have one, and update the golden only for profiles that lacked one); `add_controller("Crescendo", ...)` is no longer needed for creation but `update_controller("Crescendo", id, device_id="")` is accepted while `update_controller("Combinations", ..., device_id="")` still raises; `ChannelPlanner`/`EndpointManager` device sets contain no `""` for an unassigned Crescendo; a Crescendo slider value change on an unassigned Crescendo applies model-only and sends nothing; `remove_controller("Crescendo", id)` raises `ValueError`; the Crescendo tab with no MIDI devices renders its card, config group and matrix, and `"Crescendo" not in window._add_buttons`.
- [ ] **Step 2: Run** `python -m pytest tests/test_unassigned_devices.py tests/test_profiles.py tests/test_organ_service.py -q` — expect FAIL.
- [ ] **Step 3: Implement** as listed. Keep `ProfileStore.VERSION` at 5 (an empty `"device_id"` is already valid there for keyboards/swells; extend `profile_validation.py` so a Crescendo with `""` validates). Update the CLAUDE.md "Unassigned devices" sentence in Task 16.
- [ ] **Step 4: Run** `python -m pytest -q` — PASS (many tests build states and count controllers; fix those that assumed `crescendo is None`).
- [ ] **Step 5: Commit** `feat: Crescendo is always present and needs no MIDI device`.

### Task 8: Crescendo matrix: square cells, pinned headers, scroll to the new stage

**Files:**
- Modify: `organizer/ui/widgets/crescendo_matrix.py`, `organizer/ui/main_window.py:291-302` (`_add_panel_tab`: an option to skip the outer vertical `QScrollArea` for the Crescendo tab), `organizer/ui/panels/crescendo_panel.py:113-153` (`_add_crescendo_stage` / `_stages_changed` call `scroll_to_end`), `organizer/styles/components/checkboxes.qss:~49` (comment/size tied to `_STAGE_WIDTH`)
- Test: `tests/test_crescendo_matrix.py`

**Interfaces:**
- Produces: `CrescendoMatrix.scroll_to_end() -> None` (horizontal scrollbar to maximum). Matrix layout: cells are square (`_STAGE_WIDTH == _ROUTE_HEIGHT`, horizontal spacing equals vertical spacing, both 0); the stage header row (stage number + remove button) lives in its own non-scrolling-vertically scroll area and the row labels in another, both kept in step with the body area's scroll bars (header follows horizontal, labels follow vertical); only the body shows scroll bars, both always reachable at the bottom/right edge of the matrix viewport. The Crescendo tab gives the matrix the remaining height (stretch) with a minimum height of 220 px; the controller card and config group stay above, outside the matrix.
- Keeps: `append_stage`, `remove_stage`, `set_route_from`, `cell`, `header_texts`, `remove_buttons`, `empty_label`, `can_update_incrementally`; `grid_layout()` returns the body grid; add `header_grid_layout()`.

- [ ] **Step 1: Write failing tests**: after `render` + `show`, a cell's `width() == height()` and `grid_layout().horizontalSpacing() == grid_layout().verticalSpacing()`; `test_add_stage_scrolls_to_end` (with enough stages to overflow, after `append_stage` + `scroll_to_end` the horizontal bar is at maximum); `test_header_stays_while_body_scrolls_vertically` (body vertical scroll to max leaves the header widgets' viewport positions unchanged and visible); `test_header_follows_horizontal_scroll` (header scroll value equals body horizontal value); the existing incremental-update tests keep passing against the new grids.
- [ ] **Step 2: Run** `python -m pytest tests/test_crescendo_matrix.py -q` — FAIL.
- [ ] **Step 3: Implement** the three synced scroll areas (sync with `valueChanged`, guard against feedback), square cells, the layout change in `_add_panel_tab`/Crescendo tab, and `scroll_to_end` called after `_add_crescendo_stage`.
- [ ] **Step 4: Run** `python -m pytest tests/test_crescendo_matrix.py tests/test_refresh_scopes.py tests/test_render_counters.py -q`, then `python -m tools.profile_render` and compare with the numbers in CLAUDE.md (add stage ~50 ms, full `_render_all` ~0.7 s); a clear regression blocks the commit.
- [ ] **Step 5: Commit** `feat(ui): Crescendo matrix with pinned headers and square cells`.

### Task 9: Tab order

**Files:**
- Modify: `organizer/ui/main_window.py:256-284` (order of `_add_panel_tab` calls), `organizer/ui/render_scope.py` only if `PANEL_TAB_KEYS` order-dependent code exists
- Test: `tests/test_render_scope.py` or `tests/test_main_window_smoke.py`

- [ ] **Step 1: Write failing test** `test_tab_order`: `[tab_widget.tabText(i) for i in range(count)] == ["Instrument", "Keyboards", "Registers", "Swells", "Crescendo", "Generals", "Combinations", "Engine", "Console", "About"]`.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement** by moving the Registers `_add_panel_tab` before Swells. Check `_on_tab_changed` and any index-based code (`grep -n "setCurrentIndex\|currentIndex" organizer tests`).
- [ ] **Step 4: Run** `python -m pytest -q` — PASS.
- [ ] **Step 5: Commit** `feat(ui): Registers tab before Swells`.

---

## Batch 3 - level meter, master area, Console, concert mode

### Task 10: Output peak from the engine (Rust + protocol)

**Files:**
- Modify: `native/organ_engine/src/stats.rs` (`SharedStats.output_peak_milli: AtomicU32`, `StatsSnapshot.output_peak_milli: u32`, reset to 0 by `snapshot()` like `render_ns_max`), `native/organ_engine/src/engine.rs:~654` (before the limiter, store the max absolute sample of `mix_l`/`mix_r` of the block with `fetch_max`, in thousandths, clamped to `u32`), `native/organ_engine/src/py.rs` (`PyEngineStats.output_peak_milli`, `API_VERSION` 6), `sound/native.py` (`REQUIRED_API_VERSION = 6`), `sound/protocol.py:199-203` (`Stats.peak: float = 0.0`), `sound/process.py:325-331` (`Stats(active, underruns, limiter_active, peak=stats.output_peak_milli / 1000.0)`), `tests/sound/fakes.py:~211` (stats namespace gains `output_peak_milli=0`), `sound/README.md` (one line)
- Test: `native/organ_engine/tests/render.rs`, `tests/sound/test_process.py`, `tests/sound/test_native_engine.py`

**Interfaces:**
- Produces: `Stats(active_pipes: int, underruns: int, limiter_active: bool = False, peak: float = 0.0)`; `peak` is the pre-limiter output peak since the previous `Stats`, 0.0..; values >= 0.891 mean the limiter works (meter full scale = 1.0).

- [ ] **Step 1: Write failing tests**: Rust `output_peak_reports_loudest_block_and_resets` (render a known sine at gain such that the pre-limiter peak is about 0.5; `stats().output_peak_milli` within 495..505; second `stats()` call returns 0); Python `test_stats_carry_peak` in `tests/sound/test_process.py` (fake engine stats with `output_peak_milli=420` -> `Stats(..., peak=0.42)`); extend existing `Stats(...) ==` assertions only if their equality breaks (default `peak=0.0` keeps them).
- [ ] **Step 2: Run** `cargo test --manifest-path native/organ_engine/Cargo.toml output_peak` and `python -m pytest tests/sound/test_process.py -q` — FAIL.
- [ ] **Step 3: Implement** the Rust change (atomics only, no allocation on the audio path), bump both API versions, rebuild: `python tools/build_engine.py`.
- [ ] **Step 4: Run** `cargo test --manifest-path native/organ_engine/Cargo.toml`, `python tools/build_engine.py --check`, `python -m pytest tests/sound -q` — PASS.
- [ ] **Step 5: Commit** `feat(sound): report output peak in Stats (API 6)`.

### Task 11: Level meter and limiter lamp in the meter strip

**Files:**
- Modify: `organizer/services/sound_service.py:209-211,484-487` (`level_changed = Signal(float)`, property `level` -> 0.0 unless running, set from `Stats.peak`), `organizer/ui/meters.py` (`level_reading(peak: float) -> Reading`, a fourth bar `LEVEL`, a limiter lamp, layout for 4 bars), `organizer/ui/window_chrome.py:260-274` (`_place_meters`)
- Test: `tests/test_resource_meters.py`, `tests/test_sound_service.py`

**Interfaces:**
- Produces: `level_reading(peak) -> Reading(fraction=min(1.0, peak), text="Level -x.x dBFS" or "Level -inf")`; `ResourceMeters` draws `RAM`, `CPU`, `POLY`, `LEVEL` bars (`_NAMES` gains `"LEVEL"`, widths use `len(_NAMES)`, `meter_layout(..., bars=4)`) and a round lamp right of `LEVEL` painted with role `error` when the limiter is active and a neutral track otherwise; `tooltip_at` covers the lamp ("Limiter active"/"Limiter idle"). `SoundService.limiter_active` property if absent.
- Colour state: reuse `level_state` thresholds.

- [ ] **Step 1: Write failing tests**: `level_reading(0.5).fraction == 0.5` and text contains `-6.0`; `level_reading(0.0).text` contains `-inf`; `meter_layout(..., bars=4)` returns `None` when too narrow and a layout otherwise; `ResourceMeters` reads `level` 0 while the service is not running and the lamp state follows `limiter_changed`; `SoundService` handles `Stats(1, 0, False, 0.42)` -> `level == 0.42` and emits `level_changed(0.42)`, and `level` is 0.0 after the process stops.
- [ ] **Step 2: Run** `python -m pytest tests/test_resource_meters.py tests/test_sound_service.py -q` — FAIL.
- [ ] **Step 3: Implement.** The widget width formula `3 * bar + 2 * spacing` becomes `len(_NAMES) * bar + (len(_NAMES) - 1) * spacing + lamp_width + spacing`.
- [ ] **Step 4: Run** the same files plus `tests/test_window_chrome_and_preferences.py` — PASS.
- [ ] **Step 5: Commit** `feat(ui): output level meter with limiter lamp`.

### Task 12: Master Controls removed; Rescan in the chrome; centred status bar

**Files:**
- Create: `organizer/ui/widgets/centered_status_bar.py`
- Modify: `organizer/ui/main_window.py:137-160,383-390` (remove `master_section`, `through_button`, `scan_status`, `connection_status`, `application_status`, `rescan_button` creation; `statusBar()` replaced by the new class), `organizer/ui/window_chrome.py:119-185` (constructor param `on_rescan`, button `#rescan-midi`, role `rescan`; attribute `window.rescan_button` set by `MainWindow`), `organizer/styles/components/chrome.qss` (role `rescan` coloured like the cancelers' green role; find it in `console.qss`), `organizer/ui/panels/profiles_panel.py:55-96` (`_update_connection_status`, `_application_status_changed`)
- Test: `tests/test_window_chrome_and_preferences.py`, `tests/test_host_optional.py` (its fake window defines `statusBar`)

**Interfaces:**
- Produces: `class CenteredStatusBar(QStatusBar)` with `showMessage(text: str, timeout_ms: int = 0) -> None` (centred text, reverts to the idle text after the timeout), `clearMessage()`, `currentMessage() -> str`, `set_idle_text(text: str) -> None`; the idle text carries the MIDI connection summary and the scan state (what `connection_status`/`scan_status` showed). `MainWindow.rescan_button` is the chrome's button, so `profiles_panel` can keep `rescan_button.setEnabled(not active)`. `midi_service.set_midi_through` and the router logic stay; only the UI checkbox goes.

- [ ] **Step 1: Write failing tests**: no widget named like "Master Controls" (`window.findChildren(QGroupBox)` titles / absence of `master_section`); `window.rescan_button.objectName() == "rescan-midi"`, it lives in the chrome container next to `panic-registers`, clicking it calls `midi_service.rescan`, and it is disabled while a scan is active; `CenteredStatusBar.showMessage("x", 50)` -> label centred (`alignment`), text `x`, then idle text after the timeout (use `QTest.qWait`); `currentMessage()` returns the shown text.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement.** Keep the fake in `tests/test_host_optional.py` working (give it the new methods it needs). The bar is one thin line; its text must be readable in every theme (use `text_primary`, 11-12 px).
- [ ] **Step 4: Run** `python -m pytest -q` — PASS.
- [ ] **Step 5: Commit** `feat(ui): remove Master Controls; Rescan beside Panic; centred status bar`.

### Task 13: Concert mode

**Files:**
- Modify: `organizer/ui/panels/console_panel.py` (button `QPushButton#concert-mode` on the Console page, checkable, text `Concert mode`), `organizer/ui/main_window.py` (`_set_concert_mode(enabled: bool)`, Esc `QShortcut`, `closeEvent` untouched), `organizer/ui/window_chrome.py` (`set_concert(enabled: bool)` hides minimize/fullscreen/close and the grips)
- Test: `tests/test_console_tab.py` (or new `tests/test_concert_mode.py`)

**Interfaces:**
- Produces: `MainWindow._set_concert_mode(enabled: bool) -> None` and read-only `MainWindow.concert_mode: bool`. On: remember window state (normal/maximized + geometry), `showFullScreen()`, hide every menu bar action (`action.setVisible(False)`, the menu bar widget stays for the meters and the chrome corner), hide `tab_widget.tabBar()`, hide the status bar, switch to the Console tab, `chrome.set_concert(True)`. Off: restore all of that. Esc (`Qt.Key_Escape`, window shortcut) calls `_set_concert_mode(False)` only if `concert_mode` and `QApplication.activePopupWidget() is None` and `QApplication.activeModalWidget() is None`. Not persisted. Meters placement must work with all menu actions hidden (`_place_meters` uses `METER_MARGIN` as the left limit when no action is visible).

- [ ] **Step 1: Write failing tests**: toggling the button -> `concert_mode` True, `isFullScreen()`, tab bar hidden, status bar hidden, menu actions all invisible, Panic and Rescan buttons and meters still visible, current tab is Console; toggling again restores every one of those and the previous window state; Esc exits; Esc with a modal dialog or combo popup open (use `QApplication.activePopupWidget` patched) does not exit; the meters' `place` is called with a sane left limit while actions are hidden.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `python -m pytest tests/test_console_tab.py tests/test_window_chrome_and_preferences.py tests/test_main_window_smoke.py -q` and the new tests — PASS.
- [ ] **Step 5: Commit** `feat(ui): concert mode`.

### Task 14: Console combinations: SET button and centred number

**Files:**
- Modify: `organizer/ui/panels/console_panel.py:234-347` (`_console_build_combinations`), `organizer/ui/console_layout.py` (`side_block_width(left: int, right: int) -> int`, returns `max(left, right)`), `organizer/ui/panels/combinations_panel.py:264-275` (`_set_combination_set_mode` also syncs the console button), `organizer/ui/main_window.py` if the constant lives there
- Test: `tests/test_console_combinations.py`, `tests/test_console_layout.py`

**Interfaces:**
- Produces: checkable `QPushButton#console-comb-set` "Set" as the fourth button of the Cancel/Reset/Trigger row, registered for MIDI assignment under `COMBINATION_SET_CONTROL_ID` like the Combinations tab's checkbox (toggling it calls `_set_combination_set_mode`; `_set_combination_set_mode` updates the checkbox and this button with signals blocked, when alive). Digit buttons call `self._select_combination_digit(digit)` (not `controller.digit(..., allow_save=False)`), so with Set on, a digit saves into that slot and clears Set, exactly like the Combinations tab. The left block (digits) and right block (steps) sit in holders of equal width `side_block_width(...)`, left content right-aligned and right content left-aligned, so the number field is at the horizontal centre of the whole component.

- [ ] **Step 1: Write failing tests**: `test_console_set_button_exists_and_is_checkable`; `test_set_then_digit_saves_combination` (`organ_service.save_combination` spy called with the digit, Set cleared on both widgets); `test_set_state_is_shared_between_tabs` (checking the Combinations-tab box checks the console button and back); `test_number_field_is_centred` (after `show`/resize, centre x of `console-comb-number` within 1 px of the centre x of `console-combinations`); `side_block_width(300, 220) == 300`.
- [ ] **Step 2: Run** `python -m pytest tests/test_console_combinations.py tests/test_console_layout.py -q` — FAIL.
- [ ] **Step 3: Implement.** The middle block width becomes `4 * COMB_BUTTON_WIDTH + 3 * GAP` (`bar_width`).
- [ ] **Step 4: Run** `python -m pytest tests/test_console_combinations.py tests/test_console_layout.py tests/test_console_tab.py tests/test_combinations.py -q` — PASS.
- [ ] **Step 5: Commit** `feat(ui): SET on the Console and a centred combination number`.

### Task 15: Combination +/- step once per MIDI press

**Files:**
- Modify: `organizer/ui/main_window.py:671-707` (`_assignment_message_received`), possibly `organizer/services/midi_service.py` / `services/midi_components/engine_adapter.py` (`pulse_control_output`, origin handling), `organizer/ui/panels/combinations_panel.py:354-370`
- Test: `tests/test_midi_assignments.py` (uses `tests/fakes.py`)

**Interfaces:**
- Invariant to establish: one Note On for a combination control (`next`, `previous`, steps, ...) from a device runs its action exactly once, even if the output pulse's own Note On is mirrored back by the device or Hauptwerk; a Note Off never runs an action.

- [ ] **Step 1: Reproduce.** Write `test_combination_next_steps_once_when_pulse_is_mirrored`: assign `midi_control_id("combination", "next")` to a fake device (OUT present, so it is a confirmer), deliver one Note On, then deliver the same Note On again the way a mirror of the app's pulse would arrive (`tests/fakes.py` driver), then Note Off; assert `selected_combination` increased by exactly 1. If it already passes, trace the real path (`_assignment_message_received` -> `pulse_control_output` -> engine echo -> `AssignmentFeedback.host_message`) with a second test using a device that holds the Note On (no Off) and fix whichever of the two reproduces the endless stepping.
- [ ] **Step 2: Run** `python -m pytest tests/test_midi_assignments.py -k combination -q` — expect FAIL (this is the bug).
- [ ] **Step 3: Fix** at the point the loop closes: the output pulse must not be treated as a new press, e.g. the pulse registers an expected echo (as `send_unconfirmed` does) or is not sent to the device that originated the press (the origin is told last, per the engine's confirmer rules). Keep the console/UI button path (`_press_combination_control`) unchanged: a click still pulses once.
- [ ] **Step 4: Run** `python -m pytest tests/test_midi_assignments.py tests/test_engine_confirmation.py tests/test_midi_service.py tests/test_console_combinations.py -q` — PASS.
- [ ] **Step 5: Commit** `fix(midi): combination steps trigger once per press`.

### Task 16: Docs and full verification

**Files:**
- Modify: `CLAUDE.md` (Architecture: Crescendo may be unassigned and always exists (the `Unassigned devices` bullet), Console panel, meters, chrome, concert mode, Crescendo layout, `SafeComboBox`, `Stats.peak`, API 6), `README.md` (user-facing: concert mode, Esc, tab order), `sound/README.md` (peak field)

- [ ] **Step 1: Update** the three docs; remove statements that are now false (Master Controls, `Add Crescendo`, the coupler Crescendo/General boxes, tab order, `API_VERSION` 5).
- [ ] **Step 2: Run** `python tools/build_engine.py --check`, `cargo test --manifest-path native/organ_engine/Cargo.toml`, `python -m pytest -q` — all PASS; `python -m tools.profile_render` numbers recorded.
- [ ] **Step 3: Run the app** (`python -m organizer.main`) with the browser-less offscreen grab from Task 3, or manually: check chevrons, Engine tab alignment, Crescendo add stage scroll, concert mode in/out with Esc.
- [ ] **Step 4: Commit** `docs: visual polish, concert mode, level meter`.
