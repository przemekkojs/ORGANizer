# Console Compact Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Selectable register button size (Compact/Medium/Large), a swell slider in each keyboard's Console header, and a compact Combinations panel.

**Architecture:** Qt-free size presets and font fitting live in `organizer/ui/console_layout.py` / `organizer/ui/console_sizes.py` and are consumed by `ConsoleToggle` and `fit()`. The size is stored in `UiSettings` beside the theme. A new optional `OrganKeyboard.swell_id` links a swell to a keyboard.

**Tech Stack:** Python 3.11, PySide6, pytest. Run tests with `python -m pytest`.

**Spec:** `docs/superpowers/specs/2026-11-14-console-compact-design.md`

## Global Constraints

- Sizes: Compact 45x45, Medium 90x60 (scales 90..150 wide, 3:2, as today), Large 90x90. Compact and Large are fixed-size tiles.
- Reference labels that must fit every size: `"Lieblich gedackt 16'"` and `"Trompette harmonique 8'"`, plus all General/Crescendo/Reed/Mixture lamps.
- No hardcoded colors (theme roles only); prompts only via `ui/dialogs/messages.py`; no `QMessageBox`.
- `console_layout.py` and `console_sizes.py` stay Qt-free.
- Profile format is additive: `"swell_id"` is optional, missing = none; old profiles load unchanged.
- Tests use fakes; `ORGANIZER_DISABLE_SOUND=1` is already set in `tests/conftest.py`.
- Private names tests use stay on the facades (`MainWindow`, `OrganService`).

## Review Focus

- Profile with `swell_id` pointing at a swell that no longer exists: loads, assignment dropped (None).
- Removing a swell assigned to a keyboard: assignment cleared, no crash in Console.
- Two keyboards assigned the same swell: second assignment steals it (exclusive), first becomes None.
- 16 Generals at Compact: lamps never widen or clip the 45 px tile.
- `ui-settings.json` written by an old version (only `"theme"`) loads with Medium; saving size keeps the theme and vice versa.
- Keyboard with no swell, or Console with no keyboards: header and Combinations panel still render.

---

### Task 1: Keyboard–swell assignment in the model

**Files:**
- Modify: `organizer/models/organ_objects.py` (OrganKeyboard ~17-29, `to_dict` ~252-268, `from_dict` ~473-485 and after swells are parsed ~504)
- Modify: `organizer/services/organ_components/keyboards.py`, `organizer/services/organ_components/controllers.py:58-65`
- Modify: `organizer/services/organ_service.py` (facade)
- Test: `tests/test_keyboard_swell.py`

**Interfaces:**
- Produces: `OrganKeyboard.swell_id: str | None = None`; `OrganService.set_keyboard_swell(keyboard_id: str, swell_id: str | None) -> None` (raises `ValueError` for unknown keyboard or swell id; assigning a swell already used by another keyboard clears it there; saves).

- [ ] **Step 1: Write failing tests** in `tests/test_keyboard_swell.py`: `test_swell_id_round_trips` (to_dict/from_dict keeps it, absent key gives None), `test_unknown_swell_id_is_dropped_on_load`, `test_set_keyboard_swell_is_exclusive` (assign S to K1 then K2: K1.swell_id is None, K2.swell_id == S), `test_set_keyboard_swell_rejects_unknown_ids`, `test_removing_swell_clears_assignment`. Build state with the helpers other service tests use (see `tests/test_organ_service*.py`).
- [ ] **Step 2: Run** `python -m pytest tests/test_keyboard_swell.py -q`. Expected: FAIL (attribute/method missing).
- [ ] **Step 3: Implement** the field; serialize `"swell_id"` only when set; after both keyboards and swells are parsed in `from_dict`, set `swell_id=None` for ids not in swells; add `set_keyboard_swell` in `organ_components/keyboards.py` and delegate from `OrganService`; in `controllers.remove_controller` for kind `"Swell"` also clear keyboards pointing at it.
- [ ] **Step 4: Run** the new tests plus `python -m pytest tests -q -k "profile or organ_objects or serialization"`. Expected: PASS.
- [ ] **Step 5: Commit** `feat: assign a swell to a keyboard`.

### Task 2: Swell picker on the Keyboards tab

**Files:**
- Modify: `organizer/ui/panels/keyboards_panel.py:66-78` (form in `_render_keyboards`), add `_change_keyboard_swell(self, keyboard: OrganKeyboard, swell_id: str | None) -> None`
- Modify: `tests/test_refresh_scopes.py` (action -> panels table)
- Test: `tests/test_keyboard_swell_ui.py`

**Interfaces:**
- Consumes: `OrganService.set_keyboard_swell` (Task 1).

- [ ] **Step 1: Write failing test** `test_keyboard_card_has_swell_combo`: offscreen `MainWindow` with one keyboard and two swells; combo `QComboBox#keyboard-swell` lists "None" + both swell names; choosing the second calls through to `keyboard.swell_id == second.object_id`. Add a `test_refresh_scopes` row: changing a keyboard swell refreshes `Panel.KEYBOARDS` and `Panel.CONTROLLERS`.
- [ ] **Step 2: Run** the test file. Expected: FAIL (combo missing).
- [ ] **Step 3: Implement** a "Swell" row in the form with object name `keyboard-swell`, using `self._perform(...)` and `self._refresh(Panel.KEYBOARDS, Panel.CONTROLLERS)`. The Console rebuilds through its structure fingerprint (Task 6 adds swell ids to it).
- [ ] **Step 4: Run** `python -m pytest tests/test_keyboard_swell_ui.py tests/test_refresh_scopes.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat: swell picker on keyboard cards`.

### Task 3: Size presets and UiSettings

**Files:**
- Create: `organizer/ui/console_sizes.py`
- Modify: `organizer/ui/theming/settings.py`
- Test: `tests/test_console_sizes.py`, `tests/test_ui_settings.py` (extend if it exists)

**Interfaces:**
- Produces:
  - `class ButtonSize(str, Enum)`: `COMPACT = "compact"`, `MEDIUM = "medium"`, `LARGE = "large"`.
  - `@dataclass(frozen=True) class SizeSpec: width: int; height: int; scalable: bool; dot_lamps: bool` and `def size_spec(size: ButtonSize) -> SizeSpec`: Compact `(45, 45, False, True)`, Medium `(90, 60, True, False)`, Large `(90, 90, False, False)`.
  - `def largest_font_px(fits: Callable[[int], bool], low: int = 6, high: int = 24) -> int` (binary search, returns `low` if nothing fits).
  - `UiSettings.register_button_size: ButtonSize` (default MEDIUM) and `UiSettings.save_register_button_size(size: ButtonSize) -> None`. `save_theme` and the new saver both write `{"theme", "register_button_size"}` so neither erases the other.

- [ ] **Step 1: Write failing tests:** `test_size_specs` asserts the three tuples above; `test_largest_font_px` (fits = `lambda px: px <= 13` returns 13; never fits returns 6; always fits returns 24); `test_old_settings_file_defaults_to_medium` (file with only `{"theme": "graphite"}`); `test_saving_size_keeps_theme_and_back`; `test_invalid_size_value_falls_back_to_medium`.
- [ ] **Step 2: Run** `python -m pytest tests/test_console_sizes.py tests/test_ui_settings.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** per the interface; load both keys in one read; unknown size string -> MEDIUM.
- [ ] **Step 4: Run** the same command. Expected: PASS.
- [ ] **Step 5: Commit** `feat: register button size presets and setting`.

### Task 4: Preferences dialog dropdown

**Files:**
- Modify: `organizer/ui/dialogs/preferences_dialog.py`, `organizer/ui/main_window.py:300-310`
- Test: `tests/test_preferences_dialog.py`

**Interfaces:**
- Consumes: `ButtonSize`, `UiSettings.save_register_button_size` (Task 3).
- Produces: `QComboBox#preferences-button-size` with labels "Compact", "Medium", "Large" (data = `ButtonSize`); `MainWindow._apply_register_button_size(self) -> None` (rebuilds the Console if the size changed).

- [ ] **Step 1: Write failing tests:** combo exists, preselects the saved size, OK saves the choice, Cancel saves nothing; after OK with a changed size `MainWindow._apply_register_button_size` ran (spy).
- [ ] **Step 2: Run** `python -m pytest tests/test_preferences_dialog.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** a labeled combo ("Register button size") below Theme; `accept()` saves theme and size; after `exec()` in `MainWindow` call `_apply_register_button_size()`. `MainWindow` must create `UiSettings` before the Console is first built (it is created lazily today at `main_window.py:306`): initialize it in `__init__` when `None`.
- [ ] **Step 5: Run** the tests. Expected: PASS. **Commit** `feat: Register button size in Preferences`.

### Task 5: Layout math per size

**Files:**
- Modify: `organizer/ui/console_layout.py` (`min_toggle_width`, `toggle_height`, `fit`, `LayoutPlan`)
- Modify: `tests/test_console_layout.py`

**Interfaces:**
- Consumes: `size_spec`, `ButtonSize`.
- Produces: `min_toggle_width(general_count: int = 0, size: ButtonSize = ButtonSize.MEDIUM) -> int`, `toggle_height(width: int, size: ButtonSize = ButtonSize.MEDIUM) -> int`, and `fit(..., size: ButtonSize = ButtonSize.MEDIUM)`. Compact: width 45, height 45, lamp width never enters `min_toggle_width` (dot lamps). Large: width 90, height 90, and `min_toggle_width` still grows with generals (row lamps) but tile height stays 90. Non-scalable sizes return exactly the spec size (scroll when it does not fit). Defaults keep every existing test passing.

- [ ] **Step 1: Write failing tests:** `test_compact_tile_is_45_square_and_ignores_generals` (`min_toggle_width(16, COMPACT) == 45`); `test_large_is_90_square`; `test_fit_fixed_sizes_do_not_scale_up` (`fit` with a huge viewport returns 45 / 90 wide); `test_medium_unchanged` (existing assertions).
- [ ] **Step 2: Run** `python -m pytest tests/test_console_layout.py -q`. Expected: FAIL on the new tests only.
- [ ] **Step 3: Implement.** In `fit`, loop `range(MAX_TOGGLE_W, min_w-1, -1)` only when `size_spec(size).scalable`; otherwise test the single spec width.
- [ ] **Step 4: Run** the file. Expected: all PASS.
- [ ] **Step 5: Commit** `feat: console layout per button size`.

### Task 6: ConsoleToggle size, font and dot lamps; Console wiring

**Files:**
- Modify: `organizer/ui/widgets/console_toggle.py` (`ConsoleToggle.__init__`, `set_scale`, `IndicatorRow`), `organizer/ui/panels/console_panel.py` (`_console_build*`, `_console_apply_scale`, `_console_fingerprint`)
- Test: `tests/test_console_tab.py` (extend), `tests/test_console_toggle_sizes.py`

**Interfaces:**
- Consumes: Tasks 3 and 5.
- Produces: `ConsoleToggle(title, role, general_count, parent=None, variant=None, size: ButtonSize = ButtonSize.MEDIUM)`; `ConsoleToggle.label_font_px(self) -> int` (largest pixel size at which both reference labels wrap inside the name rect, using `QFontMetrics.boundingRect` with word wrap; computed once per `(size, width, height, general_count)` and cached at module level so all tiles of a size share one font). `ConsolePanel._console_size() -> ButtonSize` reads `self._ui_settings.register_button_size`. The structure fingerprint includes the size and every keyboard's `swell_id`.

- [ ] **Step 1: Write failing tests:** for each size, built `ConsoleToggle`s have the size from `size_spec`; `test_reference_labels_fit` renders both reference labels at the chosen font and asserts their wrapped bounding rect is inside the name label rect, for Compact, Medium and Large with 0 and 10 Generals; `test_compact_lamps_do_not_widen` (16 generals, width stays 45); `test_changing_size_rebuilds_console` (fingerprint changes).
- [ ] **Step 2: Run** `python -m pytest tests/test_console_toggle_sizes.py tests/test_console_tab.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.** Use `largest_font_px` with a `fits(px)` closure. In Compact, `IndicatorRow` is laid out as small dots along the top edge (wrap into two rows when more than fit) over the label, without changing the tile size; Medium/Large keep the current row. Pass `size` from `_console_size()` to every toggle and to `fit(..., size=...)`; the combinations panel and group switches are unchanged. Fix `_console_fixed_height` if it assumed 60 px tiles.
- [ ] **Step 4: Run** the two files plus `python -m pytest tests/test_console_layout.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat: Console tiles follow the register button size`.

### Task 7: Group header `[<] Man1 SLIDER [>]`

**Files:**
- Modify: `organizer/ui/panels/console_panel.py:436-461` (header), `_console_build_bottom` (skip swells assigned to a keyboard), `_console_update_states` (sync header sliders)
- Modify: `organizer/assets/icons/` (add `arrow-left.svg`, `arrow-right.svg`) and the icon registration used by `IconProvider`
- Test: `tests/test_console_header.py`

**Interfaces:**
- Consumes: `OrganKeyboard.swell_id` (Task 1).
- Produces: `QSlider#console-group-swell-<keyboard_id>` in the header (range 0-127, same `_set_controller_value("Swell", controller, value)` handler as the bottom sliders); `self._console_header_sliders: dict[str, tuple[ControllerObject, QSlider]]`; buttons `console-group-prev` / `console-group-next` get arrow icons from `IconProvider` instead of text.

- [ ] **Step 1: Write failing tests:** keyboard with an assigned swell has the slider between the two buttons (order in the header layout: prev, name, slider, next) and the swell has no cell in `console-bottom`; keyboard without a swell has no slider; moving the slider calls `set_controller_value`; `_console_update_states` moves the slider when the controller value changes; prev/next buttons have non-null icons and no text.
- [ ] **Step 2: Run** `python -m pytest tests/test_console_header.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.** First reproduce why the current `<`/`>` look empty (render `MainWindow` offscreen with `python -m tools.profile_render` or a `grab()`), and fix the root cause (likely QSS padding at `GROUP_BUTTON_WIDTH = 28`). The slider takes a stretch of 1 and keeps the header from widening the group (`Ignored` size policy like the name label).
- [ ] **Step 4: Run** the new file and `python -m pytest tests/test_console_tab.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat: swell slider in Console keyboard header`.

### Task 8: Combinations panel layout

**Files:**
- Modify: `organizer/ui/panels/console_panel.py:215-296` (`_console_build_combinations`), `organizer/ui/console_layout.py` (add a pure helper)
- Test: `tests/test_console_combinations.py`

**Interfaces:**
- Produces: `def digit_square_side(block_height: int, available_width: int, gap: int, columns: int = 10) -> int` in `console_layout.py`: the side of a square so two rows fill half the right block (`(block_height // 2 - gap) // 2`), capped so `columns` squares plus gaps fit in `available_width`, never below 20.
- Layout: left `QGridLayout` of two rows x 10 squares (row 1 digits `0`-`9`, row 2 `T0`-`T9`, object names unchanged: `console-comb-digit-N`, `console-comb-tdigit-N`); center the number label (`console-comb-number`) and the `console-comb-active` label under it; right the 4x3 grid exactly as the screenshot (row 1 `+`, `+10`, `+100`, `+1000`; row 2 `−`, `−10`, `−100`, `−1000`; row 3 `___0`, `__0x`, `_0xx`, `0xxx`; `+` and `−` keep `role="confirm"` and the `console-comb-next`/`console-comb-previous` names). Under the number/active column: Cancel, Reset, Trigger, each as wide as the number label. All control ids still come from `combination_controls()` and still call `pulse_control_output`.

- [ ] **Step 1: Write failing tests:** `test_digit_square_side` (pure: `block_height=120, gap=4` gives 28; width cap shrinks it; floor 20); a panel test checking all 20 digit buttons are square (width == height), that digits sit left of `console-comb-number` (x ordering), that the grid buttons sit right of it, that Cancel/Reset/Trigger widths equal the number label width, and that clicking `console-comb-digit-3` still calls `controller.digit(3, allow_save=False)` and pulses `midi_control_id("combination", "digit", 3)`.
- [ ] **Step 2: Run** `python -m pytest tests/test_console_combinations.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** the layout; keep the `button()` helper contract; remove the now unused `_spread` row for digits if nothing else uses it.
- [ ] **Step 4: Run** the new file and `python -m pytest tests/test_console_tab.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat: compact Combinations panel layout`.

### Task 9: Verify and document

**Files:**
- Modify: `CLAUDE.md` (Console tab, Theming and dialogs, Keyboards model notes), `README.md` (Preferences, Console)

- [ ] **Step 1: Run** `python -m pytest -q`. Expected: all PASS.
- [ ] **Step 2: Run the app offscreen** with `python -m tools.profile_render` and confirm no regression versus the numbers in `CLAUDE.md` (full `_render_all` about 0.7 s); then launch `python -m organizer.main`, open Preferences, switch through all three sizes, and check the Console visually with 10+ Generals.
- [ ] **Step 3: Update docs** (size presets, `swell_id`, header slider, Combinations layout, `console_sizes.py`).
- [ ] **Step 4: Commit** `docs: Console button sizes, swell assignment, combinations layout`.
