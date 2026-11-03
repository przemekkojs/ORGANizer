# Console tab — design

## Intent

The "Console" tab (currently an empty stub, `console_page` in `ui/main_window.py`) is the **performance screen**: a portrait, touch-capable (touch details come later) view the organist glances at and taps while playing. Most important: the voices and couplers panels, then the combination number. It is presentation plus direct play controls; **all configuration stays in the other tabs**.

## Goals

- Show everything needed to perform on one screen, readable at a glance.
- Voices and couplers are large, touchable toggle buttons.
- Independent of the other tabs' widgets and cheap: only the visible tab refreshes.
- Structure easy to style later with QSS (no styling now).

## Non-goals / anti-goals

- No configuration controls anywhere (no rename, assign, reorder of real data).
- No text on indicator checkboxes (the user knows what each is from their configuration).
- No styling, themes or touch-gesture work in this task.
- No scrolling of the voices/couplers area; no overlapping or clipped widgets.
- Not a failure-prone live-resizing layout engine: layout is computed when the tab opens (and on window resize).

## Screen layout (top to bottom, portrait)

1. **Profile name** (`organ_service.active_profile_name`).
2. **Combinations panel**: combination number display with `+` / `-`; digit buttons 0-9; trigger-digit buttons T0-T9; `+10 +100 +1000 -1000 -100 -10`; truncate `___0 __0x _0xx 0xxx`; `Cancel`, `Reset`, `Trigger`. Same behavior as the Combinations tab (including Set mode if the existing panel has it as a control; the Console need not show a Set checkbox).
3. **Steering strip**: small horizontal row of read-only checkboxes: first = hand steering (`active_general_id is None`), then one per General in `state.generals` order, checked for the active General.
4. **Couplers panel**: one panel, couplers as a grid, **at most 10 per row**, wrapping to further rows.
5. **Voices panel**: one group per keyboard, **all groups side by side in a single row**. Each group has a header (keyboard name, `<` and `>` buttons) and its voices flow **down a column of 10–15, then into the next column**.
6. **Crescendo / swells panel**: for Crescendo, each Swell and each General Swell: a read-only slider showing the value plus two read-only checkboxes (active, inverted).

Capacity: typical 30–50 voices over 3 manuals + pedal; max ~75–80 over 3–4 manuals + pedal (max 6 keyboards in the model).

### Sizing behavior

- Title, combinations, steering strip and crescendo/swells keep their natural height.
- Couplers and voices take the remaining height. They may grow vertically (pushing the lower panel down) up to the full screen.
- Once the console fills the screen, **nothing scrolls and groups never wrap onto a second row**: everything **shrinks** (narrower/smaller buttons and fonts) until it fits.
- Because the voice count does not change during a performance, the layout (column height per group between 10 and 15, button sizes) is computed **when the Console tab is shown** and on window resize, not on every state change.

## Voice / coupler widget (identical look and behavior)

- One large clickable/touchable button, name centered; toggle logic (like a big checkbox). Voice: `OrganService.set_voice_enabled`; coupler: `OrganService.set_coupler`, using the same error handling (`_perform`) and `_mark_combination_modified` behavior as the existing tabs.
- Above the name, a row of small **read-only** checkbox-like indicators, no text, in this order: **ReedActive**, **MixtureActive** (placeholders, always unchecked for now, but objectNamed so they can be bound later), **Crescendo** (`crescendo_enabled`), then **one per General** in `state.generals` order (`General.voice_states.get(voice_id)` / `coupler_states.get(coupler.key)`).
- Coupler name: reuse the label function `_coupler_label` from `ui/panels/keyboards_panel.py` (move to a shared helper if needed).
- Button checked state = effective state (`Voice.is_enabled`, `Coupler.is_enabled`).

## Keyboard group order (`<` `>`)

Display-only reorder of the voice groups, for the user's personalization. Does **not** change the real keyboard order in `state.keyboards`. Persisted **per profile** (stored order of keyboard `object_id`s); missing/unknown/new keyboards must be handled (unknown ids dropped, new keyboards appended). `<` on the first and `>` on the last group are no-ops (or disabled).

## Refresh behavior

- Only the active tab refreshes. While Console is the current tab, the heavy `MainWindow._render_all()` widget rebuild is skipped (but `midi_service.refresh_engine_routes()` and any other non-UI side effects it performs **must still happen**). When the user switches away from Console, the other tabs do a full render to catch up.
- While Console is active it updates incrementally from `MidiService.control_state_changed` and from its own actions (combination trigger/reset/cancel, General triggers from hardware, profile changes), without rebuilding the layout, except structural changes (profile load, voices/keyboards/Generals added or removed) which re-run the layout computation.
- Hook point: `QTabWidget.currentChanged` (no handler exists yet).

## Architecture

- New Console code lives in its own modules (e.g. `ui/panels/console_panel.py` plus small widget classes under `ui/widgets/`), following the existing facade + mixin pattern: methods callable from `MainWindow`, private names tests rely on staying on the facade.
- **Combination logic extraction (my call):** the digit / +- / truncate / trigger / cancel / reset / selected-number logic currently lives in `ui/panels/combinations_panel.py` mixin on `MainWindow`. Extract it into a small Qt-free controller class used by both the Combinations tab and the Console, so the Console does not depend on the other tab's widgets. The Combinations tab behavior must not change (existing tests keep passing).
- Widgets get stable `objectName`s and Qt dynamic properties (e.g. `checked`, `role="voice"|"coupler"`, indicator kind) so QSS can target them. No stylesheet is set.
- The tab count stays 8 (`tests/test_main_window_smoke.py` asserts it).
- Pure logic (layout computation: column split per group, button size/scale to fit given width/height and group counts; keyboard-order merge) is Qt-free and unit-tested.

## Constraints

- Python 3.11+, PySide6; tests use pytest with `QT_QPA_PLATFORM=offscreen` and fakes (`tests/fakes.py`), no pytest-qt.
- TDD; the work is large, so execute via subagent-driven development.
- Profile persistence changes go through `ProfileStore` (versioned JSON, `profile_validation.py`) and must stay backward compatible with existing profiles and the golden test `tests/golden/profile_tree.json`.

## Builder-check decisions (my calls unless marked)

- **One shared combination controller** instance owned by `MainWindow`, used by both tabs; it exposes a change notification so each view updates; the Combinations tab does a full render on return from Console.
- **Set mode:** stays a Combinations-tab-only control. The Console never saves: its digit buttons only select/trigger, so a performer cannot overwrite a combination by accident.
- **Skipping `_render_all`:** the builder audits `_render_all` and splits the non-UI side effects (at least `refresh_engine_routes()`) from widget rendering, with a test that they still run while Console is active.
- **Persistence:** a new *optional* field in the profile JSON (no version bump); absent/empty must leave existing profiles and `tests/golden/profile_tree.json` unchanged.
- **`<` / `>`** are disabled at the ends (no wrapping).
- **Structural changes** are detected by a fingerprint of (keyboards, voice ids, coupler keys, General ids) compared on refresh/tab show; no new `OrganService` signal.
- **Minimum size (yours):** voice/coupler buttons are never smaller than **75 x 75 px**; their contents (name, indicators) scale down as needed to fit inside.
- **Below-minimum fallback (my call):** if everything cannot fit at 75 x 75, the buttons stay at 75 x 75 and the Console content becomes scrollable as a last resort (never clipped, never overlapping). Normal cases do not scroll.

## Left to the builder

Exact column-height heuristic (10–15), minimum button size and font scaling, where the combination controller lives, how the profile stores the display order, the widget class names, how read-only indicators are drawn (disabled `QCheckBox` vs custom widget), slider range for Crescendo (stage index), and whether incremental refresh uses one change-listener or per-widget updates.
