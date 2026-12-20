# UI theming, custom dialogs, silent notifications — specification

Status: approved-by-brief (see task text); implementation follows this document.
Branch: `feature/ui-theming-dialogs` (no commits are made by the implementer).

## 1. Analysis of the current code

- `organizer/main.py` creates `QApplication`, then `MainWindow()`; no stylesheet, palette, font or style is set anywhere (`setStyleSheet` has zero hits). The app looks like native Windows widgets.
- Custom painting: only `ui/widgets/console_toggle.py` (`ConsoleToggle.paintEvent`, `_Indicator.paintEvent`) with hardcoded `QColor`s (`HAND_COLOR`, `CUBE_COLORS`). Matrices (`crescendo_matrix.py`, `generals_matrix.py`) are plain Qt widgets. Widgets already use dynamic properties (`checked`, `hint`, `kind`, `role`) plus `unpolish/polish`, so QSS property selectors work.
- Native prompts: ~22 call sites of `QMessageBox.warning/question` and `QInputDialog.getText/getItem` in `main_window.py`, `panels/{profiles,voices,controllers,generals,crescendo,keyboards,combinations}_panel.py`, `dialogs/{midi_devices,midi_assignment,confirm_delete}_dialog.py`. `QFileDialog` is used twice in `profiles_panel.py`. Specialised `QDialog`s: `VoiceDialog`, `AddKeyboardDialog`, `AddControllerDialog`, `MidiAssignmentDialog`, `MidiDevicesDialog`.
- Sounds: no `beep`, `QSoundEffect`, `QMediaPlayer`, `winsound` or `MessageBeep` in the project. The only sound source is the Windows system sound that `QMessageBox` (native `MessageBox` semantics/icons) triggers.
- Settings: no UI settings store exists. MIDI backend settings live in `midi-backend.json` beside `organizer.json` (`organ_service.config_path.parent`). Tests drive `MainWindow(organ, midi)` offscreen and never mock message boxes.
- Environment: Python 3.13, PySide6 6.12 (`QtSvg` available), pytest 9.

## 2. Goals / non-goals

Goals: central, JSON-driven, runtime-switchable theming with a QSS pipeline; custom frameless dialogs replacing message boxes; no system sounds from dialogs/errors; centralised icon loading; painter widgets read semantic colors.
Non-goals: MIDI/engine/state/stops/couplers/Generals/Crescendo logic; a theme-picker UI (no suitable settings place exists — API + persistence only); a custom file browser; bundling the Inter font (only `assets/fonts/.gitkeep`; falls back to system sans).

## 3. Architecture

### 3.1 Layout (data dirs sit in the `organizer` package, as proposed)

```
organizer/
  themes/<name>/{colors,typography,metrics}.json     graphite (default), light, midnight
  styles/main.qss + styles/components/*.qss          shared, placeholder-based
  assets/icons/*.svg, assets/fonts/.gitkeep          placeholder SVGs, `currentColor`
  ui/theming/
    __init__.py        public API
    theme.py           Theme dataclass, loading + validation, ThemeError
    stylesheet.py      QSS assembly + {{placeholder}} substitution
    icons.py           IconProvider (SVG -> tinted QIcon/QPixmap)
    manager.py         ThemeManager (QObject)
    settings.py        tiny ui-settings.json store (theme name)
  ui/dialogs/
    base_dialog.py     BaseDialog
    message_dialogs.py MessageDialog, ConfirmationDialog, InputDialog, ErrorDialog
    messages.py        facade: show_message/show_error/confirm/ask_text/ask_item
```

`ui/theming` imports only Qt + stdlib. Dialog modules import `theming`; `theming` never imports dialogs/panels/services (no cycles).

### 3.2 Theme files

- `colors.json`: required semantic roles `background, surface, surface_elevated, text_primary, text_secondary, accent, border, error`; additional roles `text_on_accent, hover, pressed, focus, disabled_text, success, warning, info, selection, toggle_on, toggle_on_flute, toggle_on_principal, toggle_on_string, toggle_on_mixture, toggle_on_reed, indicator_reed, indicator_mixture, indicator_crescendo, indicator_general`. Values `#RRGGBB` / `#RRGGBBAA`.
- `typography.json`: `family` (default "Inter"), `fallback_families`, `size` (pt), `size_small`, `size_title`, `weight_regular` 400, `weight_medium` 500, `weight_semibold` 600.
- `metrics.json`: `radius_small` 4, `radius_button` 6, `radius_input` 6, `radius_panel` 10, `radius_dialog` 12, `spacing`, `padding`, `icon_size`, `dialog_margin`, `border_width`.
- Validation: unreadable/malformed JSON, non-object root, wrong types, invalid color string, non-positive numbers => `ThemeError`. **Missing keys** are filled from the Graphite baseline with a logged warning (incomplete theme still loads). Unknown keys are ignored with a warning.

### 3.3 ThemeManager

`ThemeManager(QObject)`: `available_themes()`, `load(name)`, `set_theme(name) -> bool`, `theme` / `theme_name`, `color(role) -> QColor`, `color_hex(role)`, `typography`, `metrics`, `stylesheet()`, `icon(name, role="text_primary", size=None)`, `pixmap(...)`, `icon_path(name)`, `apply(app)`, signal `theme_changed(str)`.
- `set_theme` loads+validates first; on any `ThemeError` it keeps/falls back to Graphite (returns False). If Graphite itself cannot load, no stylesheet is applied (native look; error logged) — no colors are hardcoded in code.
- `apply(app)` sets the application font and `app.setStyleSheet(stylesheet())`, and sets the manager as the current one. Runtime switching = `set_theme()` which re-applies the stylesheet to the existing `QApplication` and emits `theme_changed`; no widget is recreated, so no service/state is touched.
- Single deliberate module-level accessor `current_theme_manager()` (set in `apply`, lazily created default otherwise) so deep widgets (painters, dialogs) need no plumbing. Documented as the only global.
- Painter widgets connect to `theme_changed` and call `update()`.

### 3.4 QSS

`StyleSheetBuilder` reads `styles/main.qss` and the files listed in `COMPONENT_ORDER` (buttons, inputs, tabs, tables, sliders, checkboxes, scrollbars, dialogs), concatenates, and substitutes `{{name}}` from a flat mapping (colors, `font_family`, `font_size`, `font_weight_*`, `radius_*`, metrics). An unknown placeholder raises `ThemeError` (caught by the manager => fallback); a missing component file is skipped with a warning. Semantic button roles via dynamic property: default neutral, `QPushButton[role="confirm"]` accent, `[role="destructive"]` error-toned. States covered: normal/hover/pressed/checked/disabled/focus. Widgets covered: window, tabs, buttons, checkbox, radio, combo, line/text edit, spinbox, slider, progress, table/tree/list, scrollbars, group box, tooltip, menu, status bar, dialogs.

### 3.5 Icons

`IconProvider(icons_dir)`: loads `<name>.svg`, replaces `currentColor` with the requested theme color, renders with `QSvgRenderer` into a transparent pixmap (HiDPI aware), caches by (name, color, size); cache cleared on theme change. Missing/invalid file => logs once, returns a transparent pixmap (never raises). SVGs are 24x24 viewBox, 1.75 stroke, `fill="none"`, round caps — placeholders replaceable without code changes.

### 3.6 Dialogs

- `BaseDialog(QDialog)`: `Qt.Dialog | FramelessWindowHint`, `WA_TranslucentBackground`, outer layout holding a `QFrame#dialog-surface` (QSS: surface color, border, `radius_dialog`), custom title bar (`#dialog-title`, title label + close button with `action-close`), draggable via title bar, content area, button row (`add_button(text, role, icon, result)`; consistent order: cancel left of confirm, right-aligned). Esc rejects, Enter triggers default button, close button focus-reachable, tab order natural, accessible names set. Modal by default; `setModal(False)` / `open()`/`show()` supported. Centers on the parent window.
- `MessageDialog(kind in info|warning|error|success)`, `ErrorDialog` (error kind + optional details), `ConfirmationDialog(destructive=False)` (confirm icon `action-confirm`/`action-delete`, destructive role; cancel is default for destructive), `InputDialog` (text mode and item-choice mode, optional validator, returns `(value, accepted)` semantics).
- `messages.py` facade mirrors the old call semantics: `show_message(parent, title, text, kind)`, `show_error`, `confirm(parent, title, text, *, description, destructive, confirm_text, cancel_text) -> bool`, `ask_text(parent, title, label, text="") -> (str, bool)`, `ask_item(parent, title, label, items, current=0) -> (str, bool)`. Panels import only the facade; nothing else imports `QMessageBox`/`QInputDialog` (enforced by test).
- Mapping of old semantics: `QMessageBox.warning` => `show_message(kind="warning")` (OK only); `question(Yes|Cancel, default Cancel)` => `confirm(...)` True only for Yes, default focus on Cancel; `QInputDialog.getText/getItem` => `(text, accepted)`.
- `confirm_delete()` stays as thin wrapper (same signature) using destructive confirmation.
- Specialised dialogs (`VoiceDialog`, `AddKeyboardDialog`, `AddControllerDialog`, `MidiAssignmentDialog`, `MidiDevicesDialog`) stay `QDialog` with their `QDialogButtonBox` — they inherit styling through the application stylesheet. Rebasing them on `BaseDialog` is not justified now (forms, `exec()`/`Accepted` flow and tests rely on current structure). Their internal warnings migrate to the facade.
- `QFileDialog` (2 uses, `profiles_panel`): kept **native**. A non-native Qt dialog is possible (`DontUseNativeDialog`) but loses Windows shell integration (places, network, recent) and would be a worse file explorer; native file dialogs do not play message sounds. Documented decision.

### 3.7 Silence

- No custom dialog uses `MessageBox`/`QMessageBox`; frameless Qt dialogs do not trigger `SystemAsterisk/Hand/Exclamation`.
- Project rule + test: no source file outside the facade may reference `QMessageBox`, `QInputDialog`, `QApplication.beep`, `QWidget.beep`, `winsound`, `MessageBeep`, `QSoundEffect`, `QMediaPlayer`.
- Runtime test: patch `QApplication.beep` and `winsound` (if importable) to raise; show/accept/reject every dialog kind; nothing is called.
- No global system mute, volume or other-application interference.
- Limitation: Qt-internal edit controls can in rare cases call `QApplication::beep` on invalid input; none do for the validators used here (verified by absence of validators); noted in docs.

### 3.8 Integration

`main.py`: after `QApplication(...)`: `settings = UiSettings(config_dir)`, `ThemeManager().set_theme(settings.theme)`, `.apply(app)` before `MainWindow()`. Config dir mirrors OrganService default (`~/.organizer`). `ThemeManager.set_theme` + `UiSettings.save` helper `switch_theme(name)`. `MainWindow` is unchanged except `_show_error`/warnings go through the facade. `console_toggle.py` painters read roles from the manager and update on `theme_changed`; widgets get role-based object names/properties for QSS (e.g. `ConsoleToggle[checked="true"]` handled by painter).

## 4. Acceptance criteria

1. App starts with Graphite; `QApplication.styleSheet()` non-empty, no unreplaced `{{...}}`.
2. Light/Midnight/Graphite load and validate; invalid/incomplete JSON handled as in 3.2; fallback to Graphite works.
3. `set_theme` at runtime changes stylesheet, emits `theme_changed`, keeps the same `MainWindow` object, `OrganService` state and `MidiService` untouched (tested).
4. Painter widgets use manager colors; none hardcode colors; they repaint on change.
5. All listed dialogs work, return the same values/semantics as before; rounded 12px frame via QSS from metrics.
6. Source scan finds no forbidden API outside facade; beep/sound mocks never called.
7. Missing icon does not raise; icon recolors per theme.
8. Existing test-suite still passes unchanged; new tests added; full suite run.

## 5. Risks

- Frameless + translucent dialogs on Windows: rounded corners need the translucent attribute and an inner styled frame; verified offscreen only (cannot verify visual rendering/sound on real Windows here).
- Stylesheet may restyle widgets that rely on native look (matrix tables, checkboxes in dense grids): sizes kept via `min-` properties only where required; smoke test builds the whole window with the stylesheet applied.
- Font "Inter" may be absent: fallback families; Qt substitution only.
- Painter widgets constructed before a manager is applied: lazy default manager (Graphite).
- Performance of `setStyleSheet` on switch with many widgets: single application-level call; acceptable for infrequent switching.
- Tests need `QT_QPA_PLATFORM=offscreen` (tests already do this).
