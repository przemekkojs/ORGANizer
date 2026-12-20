# Visual polish and concert mode - design

Date: 2026-12-20. Status: draft for approval.

## Intent

The functional plans are nearly done; this round returns to how the app looks and feels. Goals: compact, consistent panels; no accidental configuration changes by scrolling; a Console that can be played on stage without distractions.

## Goals / non-goals / anti-goals

- Goals: everything in the list below, delivered in three independent batches.
- Non-goals: manual sample assignment (already exists: Registers, right-click a voice, "Sample voice...", Sampler mode only; a visible button is a possible later extra); new MIDI features beyond the +/- trigger fix.
- Anti-goals: concert mode that can trap the user (exit must always work); anything that changes persisted data formats without need; hardcoded colours (theme roles only, see `docs/ui-theming.md`).

## Approaches considered

Concert mode: (A) same window, hide chrome - chosen; (B) separate full-screen Console window - rejected: Console logic lives inside `MainWindow` (refresh, fingerprint, widget registries), moving it is a large rewrite with two windows to synchronise and focus risk on stage.
Meter source: (1) peak read from the Rust limiter/master output - chosen; (2) numpy peak in the audio callback - rejected: the callback must stay `engine.render` only.

## Batch 1 - style and shared controls

1. Combo box arrow: all `QComboBox` drop-downs show a "V" chevron, not a rectangle (`organizer/styles/components/inputs.qss`, `::drop-down` / `::down-arrow`; use a tinted SVG from the icon provider).
2. Wheel safety: a combo box (and spin boxes if any) always ignores the wheel (even when focused; keys still work), so the wheel event reaches the parent scroll area. Shared subclasses used at every construction site, incl. dialogs and device combos. Sliders are out of scope.
3. Text fields get the same left text margin as combo boxes (visible on the Engine tab).
4. Alternating, subtle row backgrounds in the Generals and Crescendo matrices (theme roles; low contrast, must work in every theme).

## Batch 2 - panel layout and Crescendo

5. Keyboards, Swells, Crescendo cards: related fields on one row, e.g. `MIDI Device [combo]  CC [small field]`; Keyboards: `Assigned MIDI Device [combo]  Swell (Console Header) [combo]`.
6. Output options on one row: `Send OUT [ ]  Invert MIDI Value [ ]  Host confirmation [ ]` (labels shortened; same underlying settings).
7. Crescendo: remove "Add crescendo" (one crescendo with modes; the panel is shown at once). Horizontal spacing between stages equals vertical spacing. Adding a stage scrolls to the end. The stage header row (stage names, delete buttons, "Add stage") stays pinned; only the register rows scroll vertically, the horizontal scrollbar stays reachable without scrolling down. (Existing matrix is incremental: `append_stage` / `remove_stage`.)
8. Registers: remove the old read-only "Crescendo"/"General" checkboxes from the coupler grid (`_sync_coupler_toggles` and related sync code go too).
9. Tab order: Instrument, Keyboards, Registers, Swells, Crescendo, Generals, Combinations, Engine, Console (About stays last). `PANEL_TAB_KEYS` / tests that rely on order are updated.

## Batch 3 - Console, concert mode, master area

10. "Master Controls" section is removed. Rescan MIDI becomes a button in the window-chrome corner next to Panic, green (the canceler-button role, not orange). The "MIDI Through" checkbox is removed from the UI; router logic stays. Scan/connection/application status texts move to the bottom bar.
11. Bottom bar: one thin always-visible line (outside concert mode) showing the last message, centred, readable (size/contrast checked in every theme).
12. Meters: next to RAM / CPU / POLY a level meter (output peak) with the limiter lamp beside it, always visible. New data: `Stats` gains a peak field (0..1+), taken from the Rust master output/limiter; `API_VERSION` (Rust) and `REQUIRED_API_VERSION` bumped together; `meters.py` gets the new reading with the existing warning/error roles near clipping.
13. Concert mode: a toggle button on the Console. On: full screen above the OS taskbar; menu entries (File, Settings, ...), tabs, and bottom bar hidden; the meter strip, Panic buttons, Rescan and the toggle itself stay. Off (button or Esc): everything returns, window state restored (maximized/normal, geometry). Esc is ignored while a combo popup or dialog is open. Concert mode is not persisted across launches.
14. Console combination panel: add a SET button as the fourth of Cancel / Reset / Trigger (reuses the existing save path, `CombinationController.digit(allow_save=True)` / `save_combination`; exact behaviour as in the Combinations tab). The number field is centred on the whole panel, not on the left block: the 4-button right block gets a stretch/spacer so the number sits at the geometric centre of the 10-square left block + right block.
15. Combination "+" / "-": a Note On steps once (trigger behaviour) like other one-shot Combination buttons, with no repeat; the assignment is treated as a pulse (same mechanism as `pulse_control_output` / `combination_controls()`), so a held or mirrored Note On cannot loop.

## Constraints

- `organizer` stays free of numpy / `organ_engine` imports; the `sound` core stays Qt-free.
- Facade rule: tests use private names on `MainWindow` / `OrganService` / `MidiService`; keep them there.
- Render scope: use `_refresh(...)` with the correct `Panel` set; do not add `_render_all` calls.
- New widget text and objects follow existing naming; object names of existing widgets stay.

## Left to the builder

Exact chevron asset and margin pixels, exact row colours per theme, layout of the Crescendo pinned header (split views vs one scroll area with frozen panes), where in Rust the peak is cheapest to read, how the "+"/"-" pulse is wired (verify first that the loop comes from the missing Note Off and not from the host mirror), Esc handling detail (event filter vs shortcut), test coverage for each batch.

## Order

Batch 1, then 2, then 3 (batch 3 contains the only Rust change; rebuild with `python tools/build_engine.py`).
