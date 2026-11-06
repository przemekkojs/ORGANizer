# Theming, dialogs and silent notifications

Design and rationale: [`docs/specs/ui-theming-system.md`](specs/ui-theming-system.md).

## Layout

```
organizer/
  themes/<name>/{colors,typography,metrics}.json   graphite (default), light, midnight
  styles/main.qss, styles/components/*.qss         one shared stylesheet with {{placeholders}}
  assets/icons/*.svg, assets/fonts/                placeholder icons (currentColor), font drop-in dir
  ui/theming/   theme.py (load/validate)  stylesheet.py (QSS build)  icons.py (tinted SVG)
                manager.py (ThemeManager)  settings.py (ui-settings.json)  bootstrap.py
  ui/dialogs/   base_dialog.py  message_dialogs.py  messages.py (facade)
```

`main.py` calls `install_theme(app)` before creating `MainWindow`. The saved theme name lives in
`~/.organizer/ui-settings.json` (beside `organizer.json`); an unknown/broken theme falls back to
Graphite. Runtime switch: `switch_theme(manager, settings, "light")` (or `manager.set_theme(...)`).
It swaps the application stylesheet/font and emits `theme_changed`; no widget is recreated and no
service is touched. Users pick the theme in **Settings > Preferences...** (`ui/dialogs/preferences_dialog.py`): it previews live, saves on OK and reverts on Cancel/close/Esc.

The application palette is also built from the theme roles (`ThemeManager._build_palette`), so widgets the QSS does not reach never show the light system palette; scroll-area contents are transparent via `QScrollArea > QWidget > QWidget` in `main.qss`.

Custom-painted widgets read colors with `current_theme_manager().color("<role>")` at paint time and
repaint on `theme_changed`. Never hardcode colors in widget code.

## Add a theme

1. Copy `organizer/themes/graphite` to `organizer/themes/<name>`.
2. Edit the three JSON files (below). The folder name is the theme name (`list_themes`).
3. Try it: `ThemeManager().set_theme("<name>")`, or save it with `UiSettings().save_theme("<name>")`.

## Edit the JSON

- `colors.json`: `#RRGGBB` values only. Required roles: `background, surface, surface_elevated,
  text_primary, text_secondary, accent, border, error`. Also: `text_on_accent, hover, pressed, focus,
  disabled_text, success, warning, info, selection, toggle_on, toggle_on_flute, toggle_on_principal, toggle_on_string, toggle_on_mixture, toggle_on_reed, toggle_on_coupler_super, toggle_on_coupler,
  toggle_on_coupler_sub, indicator_reed, indicator_mixture, indicator_crescendo, indicator_general`.
  The three coupler roles are grays ordered by lightness: Super (+12) lightest, unison middle,
  Sub (-12) darkest.
- `typography.json`: `family` (default `Inter`), `fallback_families`, `size`/`size_small`/`size_title`
  (pt), `weight_regular|medium|semibold` (100-900). Inter is not bundled and font loading from
  `assets/fonts/` is not wired yet: install Inter system-wide, otherwise the fallbacks are used.
- `metrics.json`: radii (`radius_small` 4, `radius_button` 6, `radius_input` 6, `radius_panel` 10,
  `radius_dialog` 12), `spacing`, `padding`, `icon_size`, `dialog_margin`, `border_width`,
  `title_bar_height`.
- Missing **keys** (or a missing file) are filled from Graphite with a log warning. Malformed JSON,
  wrong types, bad colors or negative numbers reject the theme, which falls back to Graphite.
- QSS uses `{{role}}`, `{{font_family}}`, `{{font_size}}`, `{{font_weight_*}}` and metric names such
  as `{{radius_button}}`. An unknown placeholder rejects the stylesheet (and so the theme).
  Buttons use `role` properties: default (neutral), `confirm` (accent), `destructive` (error tone).

## Replace icons

Overwrite the files in `organizer/assets/icons/` keeping the file names (`dialog-info|warning|error|
success`, `action-confirm|cancel|close|delete|save|retry`). Use a 24x24 `viewBox`, and put
`currentColor` in strokes/fills so the icon is tinted per theme. No code changes are needed. A missing
or invalid SVG logs a warning once and renders transparent (never crashes). Icons are only loaded through
`ThemeManager.icon()/pixmap()`.

## Dialogs and silence

Application code uses only `organizer/ui/dialogs/messages.py`: `show_message/show_warning/show_error/
show_success`, `confirm(..., destructive=, default_cancel=) -> bool`, `ask_text -> (text, accepted)`,
`ask_item -> (item, accepted)`. They build frameless `BaseDialog`s (themed, 12 px radius, custom title
bar, Esc/Enter/Tab work, modal by default). Native Qt message/input dialogs are not used, so Windows does
not play message sounds; `tests/test_dialogs.py` scans the source for native message-box and sound APIs
(`beep`, `winsound`, `MessageBeep`, `QSoundEffect`, `QMediaPlayer`) and fails if any appears.

Remaining native dialogs: the two `QFileDialog` calls (export/import configuration) in
`panels/profiles_panel.py`. A non-native Qt file dialog is possible but loses Windows shell integration
(places, network, recents) and a custom browser is out of scope; native file dialogs do not play message
sounds. Specialised form dialogs (`VoiceDialog`, `AddKeyboardDialog`, `AddControllerDialog`,
`MidiAssignmentDialog`, `MidiDevicesDialog`) keep their own `QDialog`/button box and are styled through the
application stylesheet.

## Window chrome

`ui/window_chrome.py` (`WindowChrome`, created by `MainWindow._build_menu`) removes the native title bar
and adds minimize / full screen / close buttons in the top-right corner of the menu bar (icons
`action-minimize|fullscreen|fullscreen-exit|close`, QSS in `styles/components/chrome.qss`). Dragging an
empty part of the menu bar moves the window and double-click toggles maximize; the 6 px window border
resizes through eight transparent grip widgets with static resize cursors (native
`startSystemMove/startSystemResize`). The chrome's event filter sits on the window and the menu bar only,
not on the `QApplication`, so ordinary widget events never pass through Python. Trade-off of a frameless window on Windows: native
Aero Snap gestures via the title bar are not available (Win+Arrow keys still work).

## Limitations

- Verified offscreen only (Qt `offscreen` platform): rendering of the translucent/rounded frameless
  dialogs and the absence of system sounds on a real Windows desktop must be confirmed by hand.
- Offscreen has no fonts, so text could not be visually checked; Inter falls back to Segoe UI if absent.
- Qt-internal controls could in principle call `QApplication::beep`; no code path in this project does.
