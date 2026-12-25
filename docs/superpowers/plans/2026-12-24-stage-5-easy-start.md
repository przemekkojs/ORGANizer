# Stage 5: Easy Start Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Sound within minutes of installing, and a second Console window.

**Architecture:** A setting disables the host ports; a wizard produces the same instrument plan the importer uses; the Console mixin becomes a `ConsoleView` widget with a host interface.

**Tech Stack:** Python, PySide6, pytest.

**Spec:** `docs/superpowers/specs/2026-12-24-stage-5-easy-start-design.md`

**Depends on:** stage 1 (inputs), stage 6 (it changes the Console; extract afterwards). **Estimate:** 4–5 h.

## Global Constraints

- Existing installations keep the host on. No new dependencies. Themes only, no hardcoded colours.

## Review Focus

1. Host off with assignments that awaited the host: changes apply without timeouts. (Task 1)
2. Wizard cancelled midway: no profile, previous one still active, scan stopped. (Task 3)
3. A key pressed in the wizard sounds nothing and reaches no host. (Task 3)
4. A saved window position on a disconnected monitor opens on the primary one. (Task 5)
5. A register pressed in one window (or on another tab) updates the other. (Task 5)

---

### Task 1: Optional host

**Files:** Modify `organizer/ui/theming/settings.py`, `services/midi_service.py`, `services/midi_components/engine_adapter.py`, `ui/dialogs/preferences_dialog.py`; test `tests/test_host_optional.py`.

**Produces:** `UiSettings.use_external_host: bool | None` (None = decide at start: profiles exist or ports present); `MidiService.set_host_enabled(enabled)`.

- [ ] **Step 1:** Failing tests: off → ports not opened, no `virtual_midi_unavailable`, `request` applies model-only; default resolution in the three cases.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** PASS. Commit.

### Task 2: Ready instruments

**Files:** Create `organizer/services/templates.py`, `organizer/assets/instruments/{small,medium,large}.json`; modify `ui/panels/profiles_panel.py`, `packaging/organizer.spec` (assets already included); test `tests/test_templates.py`.

**Consumes:** `create_profile_from_plan`. **Produces:** `load_templates() -> list[Template]`, `Template.plan(keyboard_inputs=None) -> InstrumentPlan`; button `profile-from-template`.

- [ ] **Step 1:** Failing tests: each template creates a profile with engine mode synth, unique voices, at most 6 keyboards; an existing name gets a suffix.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** PASS. Commit.

### Task 3: Wizard

**Files:** Create `organizer/ui/dialogs/setup_wizard.py`; modify `ui/main_window.py` (menu "Setup wizard...", offered when there is no profile); test `tests/test_setup_wizard.py`.

**Consumes:** scanner, `KeyboardInput`, `Template`. **Produces:** `SetupWizard(midi_service, templates, parent)`, `result() -> tuple[Template, dict[str, KeyboardInput], dict[str, tuple[str, int]]]` (keyboards, swell CCs).

- [ ] **Step 1:** Failing tests with fake presses: two manuals on channels 1 and 2 of one port; skip pedal; cancel leaves nothing.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement; while open, the wizard consumes device notes (project 0 message filter). **Step 4:** PASS. Commit.

### Task 4: Extract `ConsoleView`

**Files:** Create `organizer/ui/widgets/console_view.py`; modify `ui/panels/console_panel.py`.

**Produces:** `ConsoleView(window, side: int = 0)` (QWidget: scroll area, build, sizing, actions) with
`rebuild()`, `refresh_states()`. `MainWindow._console_view` is the main one; the private `_console_*`
and `console_comb_*` names tests use forward to it. Stage 6 additions: divisionals belong to the
view; the transposer/recording row is built by the window and only in side 0.

- [ ] **Step 1:** `python -m pytest -q -k "console or divisional or recorder or transposer or concert or couplers"` (baseline PASS).
- [ ] **Step 2:** Move the logic without behaviour changes. **Step 3:** Same command → PASS without editing tests. Commit `refactor: console as a widget`.

### Task 5: Second window (the other half of the console)

**Files:** Create `organizer/ui/console_split.py` (Qt-free), `organizer/ui/console_window.py`; modify
`ui/panels/console_panel.py`, `ui/widgets/console_view.py`, `ui/main_window.py`,
`ui/theming/settings.py`, `organizer/main.py`; test `tests/test_console_split.py`,
`tests/test_console_window.py`.

**Produces:** `split_console(keyboard_order, couplers) -> ((ids, couplers), (ids, couplers))`;
menu View > "Second console window" (`MainWindow.second_console_action`);
`UiSettings.second_console: dict` (`open`, `geometry`, `maximized`, `fullscreen`),
`save_second_console(state)`; `MainWindow.restore_second_console()`.

- [ ] **Step 1:** Failing tests: the split table of the spec for 1-6 keyboards; shared panels in both;
  aids and Concert only in the main one; a press in one window updates the other, also from the
  Registers tab; a removed/renamed keyboard rebuilds both; a profile load rebuilds the second;
  closing it restores the full console; closing the main window closes it and keeps `open`;
  off-screen geometry is reset; F11/Esc.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** `python -m pytest -q` → PASS. Commit.
