# UI performance rebuild and Console/Voices/Generals polish - Design

Date: 2026-11-05. Status: draft for approval. Plan: `docs/superpowers/plans/2026-11-05-ui-performance-and-console-polish.md`.

## Intent

The app stalls when the user changes tabs or edits anything on a populated instrument. Adding one Crescendo stage with 160 voices takes 0.6-2 s offscreen (the user reports 10+ s on a real window with many stages). Measured cause (profile of 12 sequential `add_crescendo_stage` + render, 4 keyboards / 160 voices / 48 couplers, themed):

- Every user action ends in `MainWindow._render_all()` (47 call sites), which clears and rebuilds **all** panels (`_render_widgets`, `main_window.py:360`), regardless of which tab is visible or what changed.
- `CrescendoMatrix.render` is ~60% of the cost: it builds a full rows x stages grid of `QWidget`+`QHBoxLayout`+`QCheckBox` and is rebuilt entirely on each added stage (cost grows with stages, so adding the Nth stage is O(rows x N)).
- A Python app-wide event filter (`window_chrome.py:133`) receives ~308k events during 4 rebuilds (~18% of time).
- `VoicesPanel._voice_row` builds five widgets per voice, three of them read-only indicators.

## Goals

1. A user action re-renders only the panels whose data it changed, and only when their tab is visible; hidden panels are marked dirty and rendered once when shown.
2. Adding/removing a Crescendo stage touches only that stage's column.
3. Remove per-event Python overhead from the whole-app event filter.
4. Voices screen: drop the four read-only indicators (Crescendo, General, Reed cancelled, Mixture cancelled).
5. Generals configuration: remove the spurious "(Unavailable)" suffix on every register.
6. Console: voice/coupler tiles are 3:2 rectangles with a 90x60 px minimum; octave couplers are visually distinct (grayscale); no cap on tiles per row.

## Non-goals / anti-goals

- No language/framework change, no engine-thread move (the MIDI engine already runs on its own threads; see CLAUDE.md). Revisit only if measurements after this work still show UI-thread stalls.
- No change to MIDI protocol, confirmation flow, profile file formats or model classes.
- Console tab stays a tab (a detached window does not by itself speed anything up).
- Generals matrix incremental update is out of scope (same pattern as Crescendo; do it only if measured slow after this work).
- Anti-goal: faster but visually stale. Any refresh the old full render performed implicitly must still happen (engine routes via `_refresh_non_ui`, Console refresh, toggles sync).

## Decisions (mine unless marked "user")

- Process (user): spec first (this document), then tests first (TDD) for every task, executed task-by-task with independent review (subagent-driven).
- Granularity: panel groups `KEYBOARDS`, `CONTROLLERS` (swell, general swell, crescendo config + matrix), `GENERALS`, `VOICES`, `COMBINATIONS`, `PROFILES`. Profile load/create/delete still marks everything.
- Console tiles (user): ratio 3:2, minimum 90x60. Where a Console has many Generals the width floor stays `indicator_min_width(general_count)` (lamps must not clip) and the height follows the ratio - my call.
- Console coupler grayscale (user: up = lightest, plain = middle, down = darkest) implemented as three new theme roles in every theme; lit fill uses the role, unlit uses the existing dim tint.
- "Unavailable" (my diagnosis, to be confirmed by a failing test first): availability is computed from the keyboard device's **physical output** (`is_output_connected(keyboard.device_id)`), but voices/couplers are delivered through the host (virtual) port, so any keyboard without a connected OUT marks all its registers unavailable. Intended meaning: "cannot be sent" = no keyboard assignment, or host path down (`driver.virtual_midi_error`).

## Success criteria

- Counted work, not wall time, is asserted in tests (widgets built, panel renders), so tests are stable. Offscreen timing is reported by `tools/profile_render.py`: at 160 voices / 12 stages, adding a stage < 150 ms and `_render_all` on the Console tab < 20 ms (targets, not test gates).
- All existing tests pass (`python -m pytest`).
