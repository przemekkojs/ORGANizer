# Code Structure Refactor Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Split the oversized classes (`MidiService`, `OrganService`, `MainWindow`, `MidiDriver`, `ProfileStore`, `organ_objects`) into small single-responsibility components driven by a facade, with zero behaviour change.

**Architecture:** Each large class stays as the public facade (same module path, class name, public methods, Qt signals). Its internals move into component classes/modules in new sibling packages; the facade builds them and delegates. Pure extraction: no reordering of operations, locks or threading.

**Tech Stack:** Python 3.11+, PySide6, python-rtmidi, pytest (fakes in `tests/fakes.py`).

**Spec:** `docs/superpowers/specs/2026-11-02-code-structure-refactor-design.md`

## Global Constraints

- Public API of `MidiService`, `OrganService`, `MainWindow`, `MidiDriver` unchanged: class names, public methods, Qt signals, arguments.
- Existing import paths keep working: `organizer.services.midi_service`, `organizer.services.organ_service`, `organizer.ui.main_window`, `midi.driver`, `organizer.models.organ_objects` (re-export moved names).
- `MidiService` must still expose `_devices`, `_rescan()`, `_apply_couplers()`; `MainWindow._apply_combination_states` must stay callable on the class (tests use it).
- Package names: `organizer/services/midi_components/`, `organizer/services/organ_components/`, `organizer/ui/panels/` (never `services/midi/`).
- `organizer` depends on `midi`, never the reverse; `midi` stays Qt-free.
- No behaviour changes, no bug fixes; keep lock/queue/thread semantics and operation order.
- Target ≤ ~600 lines per file (soft; `main_window.py` may slightly exceed).
- `python -m pytest` must pass after every task; one commit per task on branch `refactor/split-large-classes`.
- Update `CLAUDE.md` architecture section to describe the new layout (final task).

## Review Focus

- Threading: send queue, `_lock`, `_endpoint_config_lock` used from the same threads as before after extraction.
- Echo suppression windows (`_recent_mirrors`, pending voice/coupler echoes) keep their timing and keys.
- Qt signals of `MidiService` still emitted from the same context (worker vs UI thread).
- Circular imports between facade and components (components must not import the facade).
- Persisted formats (profile JSON, `midi-backend.json`) unchanged byte-for-byte for the same state.

---

### Task 0: Branch and API-surface guard

**Files:**
- Create: `tests/test_public_api.py`

**Interfaces:**
- Produces: a test pinning the public surface so later tasks can't silently drop it.

- [ ] **Step 1:** Create branch `refactor/split-large-classes` from `main`; run `python -m pytest` and record the passing baseline.
- [ ] **Step 2:** Write `test_public_api.py`: for each of `MidiService`, `OrganService`, `MainWindow`, `MidiDriver`, assert that a hard-coded list of names (every non-underscore attribute present today, plus `MidiService._devices/_rescan/_apply_couplers` and `MainWindow._apply_combination_states`) satisfies `hasattr(cls, name)`; also assert the `MidiService` Signal names. Generate the lists by introspecting the current classes once and pasting them in.
- [ ] **Step 3:** Run `python -m pytest tests/test_public_api.py -v`; expect PASS.
- [ ] **Step 4:** Commit `test: pin public API of facade classes`.

### Task 1: Extract helpers and background jobs from MidiService

**Files:**
- Create: `organizer/services/midi_components/__init__.py`, `jobs.py`, `helpers.py`
- Modify: `organizer/services/midi_service.py`

**Interfaces:**
- Produces: `jobs.Task`, `jobs.TaskSignals`, `jobs.SynchronousSend` (moved from `_Task`, `_TaskSignals`, `_SynchronousSend`); `helpers.make_device`, `matches_scan`, `echo_key`, `note_enabled` (moved module functions). `midi_service.py` re-imports them under the old private names.

- [ ] **Step 1:** Move the classes/functions verbatim into the new modules, import them back in `midi_service.py`.
- [ ] **Step 2:** `python -m pytest`; expect all PASS.
- [ ] **Step 3:** Commit `refactor: extract MidiService jobs and helpers`.

### Task 2: Extract MidiService components

**Files:**
- Create in `organizer/services/midi_components/`: `scanner.py` (`DeviceScanner`: `_rescan`, `scan_*`, `_effective_info`, `_owning_profile_id`), `endpoints.py` (`EndpointManager`: `_configure_device_endpoints`, `_set_endpoint_connection`, `_resolve_endpoint`, `_register_assigned_devices`, connection state queries), `assignments.py` (`AssignmentFeedback`: `_emit_assignment_message`, `sync_control_outputs`, `pulse_control_output`, `mirror_input_message`, echo recording), `organ_output.py` (`OrganOutput`: voice/coupler sending, send queue and thread, `_wait_for_message`, pending echoes), `channels.py` (`ChannelPlanner`: `suggested_channel`, `validate_channel_assignment`, `_preferred_channel`)
- Modify: `organizer/services/midi_service.py`

**Interfaces:**
- Consumes: Task 1 modules.
- Produces: component classes taking a shared context object (`MidiContext` dataclass in `midi_components/context.py` holding `organ_service`, `driver`, `lock`, `endpoint_config_lock`, device/endpoint dicts) in the constructor; none import `MidiService`. `MidiService` keeps all public methods as one-line delegates and exposes `_devices`, `_rescan`, `_apply_couplers` as delegating attributes/properties.

- [ ] **Step 1:** Do one component at a time in the order channels → organ_output → endpoints → scanner → assignments; after each, run `python -m pytest` and expect PASS.
- [ ] **Step 2:** Verify `midi_service.py` is a thin facade (≈ ≤ 500 lines) and `test_public_api.py` passes.
- [ ] **Step 3:** Commit once per component (`refactor: extract <component> from MidiService`).

### Task 3: Split OrganService

**Files:**
- Create in `organizer/services/organ_components/`: `helpers.py` (`new_id`, `stable_endpoint_id`, `required_name`, `string`, `optional_string`, validators, `device_scopes_overlap`), `profiles.py`, `combinations.py`, `crescendo.py`, `generals.py`, `keyboards.py` (keyboards + couplers), `voices.py`, `controllers.py`, `midi_assignments.py`
- Modify: `organizer/services/organ_service.py`

**Interfaces:**
- Produces: manager classes constructed with the shared `OrganState` holder and callbacks for `save`/`_persist_*`; `OrganService` keeps every public method as a delegate and keeps `state`, `config_path`, `device_infos`.

- [ ] **Step 1:** Extract helpers first, then one manager at a time (generals → keyboards → voices → controllers → midi_assignments → combinations → crescendo → profiles); run `python -m pytest` after each; expect PASS.
- [ ] **Step 2:** Confirm `organ_service.py` is a thin facade and public API test passes.
- [ ] **Step 3:** Commit per manager.

### Task 4: Split MainWindow into panels

**Files:**
- Create in `organizer/ui/panels/`: `keyboards_panel.py`, `controllers_panel.py`, `generals_panel.py`, `combinations_panel.py`, `crescendo_panel.py`, `voices_panel.py`, `profiles_panel.py` (profiles, import/export, device status)
- Modify: `organizer/ui/main_window.py`

**Interfaces:**
- Produces: panels as `QWidget` subclasses taking `(organ_service, midi_service, parent)`, rendering and handling their own actions, emitting signals for cross-panel needs; `MainWindow` composes them, keeps `_poll_midi` and `_apply_combination_states` (same signature, still callable on the class), `closeEvent`, menu and status handling.

- [ ] **Step 1:** Extract panels in the order voices → generals → keyboards → controllers → crescendo → combinations → profiles; after each run `python -m pytest` (expect PASS) and launch the app (`python -m organizer.main`) to confirm the window opens and the panel renders.
- [ ] **Step 2:** Commit per panel.

### Task 5: Split driver, profile store and models

**Files:**
- Create: `midi/couplers.py`, `midi/channel_mapping.py`, `midi/driver_config.py`; `organizer/services/profile_io.py`, `profile_validation.py`; `organizer/models/serialization.py`
- Modify: `midi/driver.py`, `organizer/services/profile_store.py`, `organizer/models/organ_objects.py`

**Interfaces:**
- Produces: `MidiDriver` keeps public API and imports of `ChannelMappingStrategy`/`AssignedChannelMapping` from `midi.driver`; `ProfileStore` keeps its public methods; `organ_objects` re-exports `OrganState`, dataclasses, `midi_control_id`, `coupler_midi_note`, `combination_controls`. `midi/` must not import Qt or `organizer`.

- [ ] **Step 1:** Extract driver pieces, run `python -m pytest`; then profile store; then models. Expect PASS after each.
- [ ] **Step 2:** Commit per file.

### Task 6: Docs and final check

**Files:**
- Modify: `CLAUDE.md`, `midi/README.md` (if driver layout is described)

- [ ] **Step 1:** Update the architecture section of `CLAUDE.md` to describe facades and component packages.
- [ ] **Step 2:** Run `python -m pytest`; expect all PASS. Check file sizes: `find . -name "*.py" | xargs wc -l | sort -rn | head`; no source file far above ~600 lines.
- [ ] **Step 3:** Tell the user to smoke-test the app with loopMIDI (device scan, assignment, combinations, Crescendo) and optionally compare `midi.traffic` logs.
- [ ] **Step 4:** Commit `docs: describe new component layout`.
