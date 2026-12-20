# Voice Types, Footage and Reed/Mixture Cancelers Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Voices get a type and optional footage, are labelled `Name Footage'` and sorted organ-style. Per-keyboard and general Reed/Mixture cancelers silence voices toward Hauptwerk without touching their hand registers. The cancelers are MIDI-assignable.

**Architecture:** `Voice` gets `voice_type`, `footage` and a runtime `cancelled` flag. `Voice.is_enabled` now also returns False while the voice is cancelled, so every existing send path (request, flush, Crescendo, Generals, recall) respects the cancelers automatically. A new `CancelerManager` component owns the canceler state. It recomputes `cancelled` on every relevant mutation and sends the resulting sounding differences **to the host only**, unconfirmed, through a new `EngineAdapter.send_host`. Canceler controls become `"canceler"` MIDI controls routed like `controller-active`, but never to the host.

**Tech Stack:** Python 3.11+, PySide6, pytest, existing `tests/fakes.py` (`FakeEngine`).

**Spec:** `docs/superpowers/specs/2026-11-04-voice-types-and-cancelers-design.md`

## Global Constraints

- `midi/` stays Qt-free and unchanged.
- Facade + components: new logic lives in `organizer/services/organ_components/cancelers.py`; `OrganService` only delegates.
- Voice types, persisted string values, in sort order: `flute`, `string`, `principal`, `mixture`, `reed`. UI labels: "Flue – Flute", "Flue – String", "Flue – Principal", "Mixture", "Reed". Default `principal`.
- Footage regex (after trimming): `^\d+(\s+\d+/\d+)?'?$|^\d+/\d+'?$`. Stored without `'`, with single spaces. Displayed with exactly one `'`.
- Sort: footage value descending, no footage last → type order → name case-insensitive → voice_id.
- Canceler control IDs: `midi_control_id("canceler", "reed"|"mixture", <keyboard_id>|"general")`.
- Canceler routes never include the host, whatever `host_confirms` says.
- Device voice-assignment feedback and the voice toggles in Registers/Console keep showing `voice.enabled` (the hand register).
- UI copy: "Reeds off", "Mixtures off" (checked = engaged). Per-voice read-only boxes: "Reed cancelled", "Mixture cancelled".
- Full suite green at every commit: `python -m pytest`.

## Review Focus

1. A voice moved onto, or off, a keyboard whose canceler is on → it must go silent / sound again at once (host Off/On).
2. A voice's type edited to or from reed/mixture while a canceler is on → same immediate host Off/On.
3. Combination recall or Crescendo turning on a cancelled voice → nothing goes to the host; the voice sounds once the canceler is released.
4. Loading a profile saved with cancelers on → `cancelled` flags are correct right after load, before any canceler toggle.
5. Removing a keyboard → its canceler MIDI assignments are pruned and stop being routed.

---

### Task 1: Voice type, footage, label and sort (model + persistence)

**Files:**
- Create: `organizer/models/voice_types.py`
- Modify: `organizer/models/organ_objects.py` (`Voice`, `OrganKeyboard`, `OrganState`, `to_dict`/`from_dict`), `organizer/models/__init__.py` (exports)
- Modify: `tests/golden/profile_tree.json` (regenerate)
- Test: `tests/test_voice_types.py`

**Interfaces:**
- Produces, in `organizer/models/voice_types.py`:
  - `class VoiceType(str, Enum)`: `FLUTE="flute"`, `STRING="string"`, `PRINCIPAL="principal"`, `MIXTURE="mixture"`, `REED="reed"` (declaration order = sort order); `VOICE_TYPE_LABELS: dict[VoiceType, str]`
  - `normalize_footage(text: str | None) -> str | None`: `None`/blank → `None`; invalid → `ValueError("Footage must be a number like 8, 2 2/3 or 1/2")`
  - `footage_value(footage: str | None) -> Fraction | None`
  - `voice_label(voice) -> str`
  - `voice_sort_key(voice) -> tuple`
- `Voice` gains `voice_type: VoiceType = VoiceType.PRINCIPAL`, `footage: str | None = None` and `cancelled: bool = field(default=False, repr=False, compare=False)`, which is runtime only and never persisted.
- `Voice.is_enabled` → `(base or crescendo_enabled) and not cancelled`.
- `OrganKeyboard` gains `reed_off: bool = False`, `mixture_off: bool = False`. `OrganState` gains `general_reed_off: bool = False`, `general_mixture_off: bool = False`, and the method `refresh_cancellations() -> None`, which sets every voice's `cancelled` from the canceler fields and the keyboards' `voice_ids`.
- Persistence: voice dict keys `"type"` and `"footage"`; keyboard keys `"reed_off"` and `"mixture_off"`; top-level keys `"general_reed_off"` and `"general_mixture_off"`. All are optional on load, with the defaults above. An unknown `"type"` value raises `ValueError`. `from_dict` calls `refresh_cancellations()` before returning.

- [ ] **Step 1: Write failing tests** in `tests/test_voice_types.py`:
  - `normalize_footage("8") == "8"`, `("8'") == "8"`, `(" 2  2/3' ") == "2 2/3"`, `("1/2") == "1/2"`, `("") is None`, `(None) is None`; `pytest.raises(ValueError)` for `"IV"`, `"8''"`, `"2/"`, `"abc"`.
  - `footage_value("2 2/3") == Fraction(8, 3)`
  - `voice_label(Voice(0, "Principal", footage="8")) == "Principal 8'"`; `voice_label(Voice(0, "Mixtur IV", voice_type=VoiceType.MIXTURE)) == "Mixtur IV"`
  - sorting `[Trompete 8' reed, Mixtur (no footage), Bourdon 16' flute, Principal 8' principal, Gamba 8' string, Flöte 8' flute, Quinte 2 2/3' principal]` with `voice_sort_key` gives `Bourdon 16', Flöte 8', Gamba 8', Principal 8', Trompete 8', Quinte 2 2/3', Mixtur`
  - `cancelled=True` makes `is_enabled` False even with `enabled=True` and `crescendo_enabled=True`
  - `refresh_cancellations`: a reed on a keyboard with `reed_off=True` is cancelled; a flute on the same keyboard is not; with `general_mixture_off=True`, a mixture on any keyboard is cancelled; a reed on two keyboards is cancelled when only one of them has `reed_off`.
  - round trip `OrganState.from_dict(state.to_dict())` keeps type, footage, the keyboard flags and the general flags, and sets `cancelled`; a voice dict without `"type"`/`"footage"` loads as principal/None; `"type": "bogus"` raises `ValueError`.
- [ ] **Step 2:** `python -m pytest tests/test_voice_types.py -v`. Expected: FAIL (import error).
- [ ] **Step 3:** Implement the interfaces above (`fractions.Fraction`; `voice_sort_key` = `(footage is None, -(value or 0), type order index, name.casefold(), voice_id)`).
- [ ] **Step 4:** `python -m pytest tests/test_voice_types.py -v`. Expected: PASS.
- [ ] **Step 5:** Regenerate the golden file with `ORGANIZER_UPDATE_GOLDEN=1 python -m pytest tests/test_profile_golden.py` (PowerShell: `$env:ORGANIZER_UPDATE_GOLDEN=1; python -m pytest tests/test_profile_golden.py; Remove-Item Env:ORGANIZER_UPDATE_GOLDEN`). Check that the diff only adds the new keys. Then run `python -m pytest`. Expected: all PASS.
- [ ] **Step 6: Commit** `feat: voice type, footage, label and sort model`

### Task 2: Service API for type/footage and sorted sections

**Files:**
- Modify: `organizer/services/organ_components/voices.py`, `organizer/services/organ_service.py` (facade signatures), `organizer/services/organ_components/helpers.py:61` (label), `organizer/services/midi_components/engine_adapter.py:137` (route label)
- Test: `tests/test_voice_types.py` (service section)

**Interfaces:**
- Consumes: Task 1.
- Produces:
  - `OrganService.add_voice(keyboard_id: str, name: str, voice_type: VoiceType = VoiceType.PRINCIPAL, footage: str | None = None) -> Voice`
  - `OrganService.update_voice(voice_id, *, name=None, voice_type: VoiceType | None = None, footage: str | None | _Unset = UNSET)`. Footage is cleared by passing `None` explicitly. Put the `UNSET` sentinel in `voice_types.py`.
  - `voices_for_keyboard` returns voices sorted with `voice_sort_key`. `keyboard.voice_ids` storage order is unchanged.
  - Footage goes through `normalize_footage`, which raises `ValueError` on bad input.

- [ ] **Step 1: Failing tests:** `add_voice(kb, "Trompete", VoiceType.REED, "8'")` stores `footage == "8"` and the reed type; `update_voice(id, footage=None)` clears footage; `update_voice(id, footage="IV")` raises `ValueError` and leaves the voice unchanged; `voices_for_keyboard` returns sort order even when added in a different order, while `keyboard.voice_ids` keeps insertion order; type and footage survive `OrganService(path)` reload.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement. Use `voice_label` in `helpers.py:61` and in the `build_routes` voice label. (Type changes interact with cancelers; Task 3 hooks `update_voice` for that.)
- [ ] **Step 4:** `python -m pytest`. Expected: all PASS.
- [ ] **Step 5: Commit** `feat: voice type/footage in service, sorted sections`

### Task 3: CancelerManager — state, cancellation and host-only sends

**Files:**
- Create: `organizer/services/organ_components/cancelers.py`
- Modify: `organizer/services/organ_service.py` (construct the component, delegate), `organizer/services/organ_components/voices.py` (`set_voice_enabled` guard, plus hooks in `update_voice`, `assign_voice`, `remove_voice`, `remove_voices`), `organizer/services/organ_components/combinations.py:42` (recall guard), `organizer/services/midi_components/engine_adapter.py` (`send_host`)
- Test: `tests/test_cancelers.py`

**Interfaces:**
- Consumes: Tasks 1–2; `OrganService._request_change`; requester attribute `self._requests.requester`.
- Produces:
  - `EngineAdapter.send_host(control_id: str, value: int) -> bool`: `send_unconfirmed(route.key, value, {HOST})`; False without a route or `send_unconfirmed`.
  - `CancelerManager(ctx)` with:
    - `canceler_state(kind: str, scope: str) -> bool`, where `kind` is `"reed"`/`"mixture"` and `scope` is a keyboard_id or `"general"`. `ValueError` for an unknown kind or keyboard.
    - `set_canceler(kind, scope, engaged: bool, confirmed: bool = False) -> bool`: unless `confirmed`, first tries `_request_change(midi_control_id("canceler", kind, scope), int(engaged), int(current))`. If that is pending it returns False without changing the model. Otherwise it applies and returns True when the state changed.
    - `transition(mutate: Callable[[], None]) -> None`: snapshots each voice's `is_enabled`, runs `mutate`, calls `state.refresh_cancellations()`, then calls `requester.send_host(midi_control_id("voice", id), int(now))` for every voice whose `is_enabled` changed **and** whose `cancelled` changed. Pure hand-register changes still go through the normal flow. Saves at the end.
  - Facade: `OrganService.canceler_state`, `OrganService.set_canceler`, `OrganService._cancelers`.
  - `set_voice_enabled`: when `voice.cancelled`, update the model only (`voice.enabled = enabled`, save, return True) and never call `_request_change`.
  - Combination recall: skip the request for cancelled voices (model-only user state, as `recall` origin would set).
  - `add_voice`, `update_voice` (type change), `assign_voice`, `remove_voice`, `remove_voices` and keyboard removal (`organizer/services/organ_components/keyboards.py`) run their mutation inside `transition`.

- [ ] **Step 1: Failing tests** (use the `_engine_organ` pattern from `tests/test_midi_assignments.py:1399`: `OrganService` + `FakeEngine` + `EngineAdapter`; voice route key `voice_key(voice_id)` from `midi.messages`/the adapter):
  - `test_engaging_reed_canceler_sends_host_off_only`: reed voice with `enabled=True` (set via model + `refresh`). `set_canceler("reed", kb, True)` → `engine.unconfirmed == [(voice_key(id), 0, {"host"})]`, `engine.requests == []`, `voice.enabled is True`, `voice.cancelled is True`.
  - `test_releasing_canceler_sends_host_on_when_still_enabled`: then `set_canceler(..., False)` → appends `(key, 1, {"host"})`.
  - `test_general_canceler_wins_over_keyboard`: general on and keyboard on, keyboard released → no send, still cancelled.
  - `test_flute_never_cancelled`: flute on a keyboard with reed_off and mixture_off → no sends, `cancelled is False`.
  - `test_hand_toggle_while_cancelled_is_model_only`: `set_voice_enabled(id, True)` → returns True, `voice.enabled`, no requests/unconfirmed. Release → host On.
  - `test_type_change_into_reed_under_canceler_sends_off` and back to flute → On (Review Focus 2).
  - `test_assign_to_cancelled_keyboard_sends_off` / `test_remove_from_cancelled_keyboard_sends_on` (Review Focus 1).
  - `test_recall_and_crescendo_do_not_send_cancelled_voice`: a combination with the voice on, recalled under a canceler → no request for that voice key. A Crescendo stage enabling it → none either. Release → host On (Review Focus 3).
  - `test_canceler_state_persists_and_refreshes_on_load`: engage, reload `OrganService(path)` → `canceler_state` True, voice `cancelled` (Review Focus 4).
  - `test_without_requester_cancelers_are_model_only`: no adapter → no exception, flags change.
- [ ] **Step 2:** `python -m pytest tests/test_cancelers.py -v`. Expected: FAIL.
- [ ] **Step 3:** Implement the interfaces above.
- [ ] **Step 4:** `python -m pytest`. Expected: all PASS (existing tests unaffected: nothing is cancelled by default).
- [ ] **Step 5: Commit** `feat: reed/mixture cancelers silence voices toward the host`

### Task 4: Canceler MIDI controls, device presses and host echoes

**Files:**
- Modify: `organizer/services/organ_components/midi_assignments.py` (`midi_control_ids`, `midi_control_states`, `set_midi_control_state`), `organizer/services/organ_service.py:_apply_assigned_midi_change`, `organizer/services/midi_components/engine_adapter.py` (`build_routes` assigned list, `_intercept_press`, `_apply_hand_press`), `organizer/services/organ_components/requests.py` (`apply_midi_change` external echo), `organizer/services/midi_service.py:_emit_assignment_message` (add `canceler` to the engine-applied kinds when the device is a confirmer, like `controller-active`)
- Test: `tests/test_cancelers.py` (MIDI section)

**Interfaces:**
- Consumes: Task 3 (`set_canceler(..., confirmed=True)`, `send_host`).
- Produces:
  - Four canceler control IDs per keyboard pair plus the general pair, all present in `midi_control_ids()`, with states from `canceler_state`.
  - `set_midi_control_state(canceler id, on)` → `set_canceler`.
  - `_apply_assigned_midi_change`: `kind == "canceler"` → `set_canceler(parts[0], parts[1], bool(value), confirmed=True)`.
  - `build_routes`: canceler controls go in the `assigned` list. Confirmers are `devices(assignment)` only, and `HOST` is never added.
  - `_intercept_press` also intercepts a `voice` route when that voice is `cancelled`. For cancelled voices, `_apply_hand_press` echoes `voice.enabled` (the hand register) to the pressing device instead of the effective state.
  - External host Note On (`apply_midi_change(..., external=True)`, value 1) for a cancelled voice: apply to the model as today, then `requester.send_host(control_id, 0)`.

- [ ] **Step 1: Failing tests:**
  - every keyboard's and the general pair's canceler IDs are in `midi_control_ids()`; `set_midi_assignment` accepts them; `remove_keyboard` prunes that keyboard's assignments (Review Focus 5).
  - with assignment `MidiControlAssignment(3, 10, ["pad"], host_confirms=True)` on a canceler: `engine.resolver(ControlKey("note", 3, 10)) == {"pad"}` (no host).
  - with that assignment, `set_canceler(...)` → `engine.requests == [(key, 1, 0)]` and the model is unchanged; `engine.on_apply(key, 1)` → engaged, host Off sent for the sounding reed.
  - `press_interceptor(voice_key(id), 1, "pad")` on a cancelled voice returns True; after processing events `voice.enabled is True`, `engine.unconfirmed` contains `(voice_key(id), 1, {"pad"})` and no host entry.
  - `engine.on_external(voice_key(id), 1)` on a cancelled voice → `voice.enabled is True` and `(voice_key(id), 0, {"host"})` is in `engine.unconfirmed`.
  - `set_midi_control_state(canceler id, True)` from a device without an OUT (no requester route) engages model-only.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** `python -m pytest`. Expected: all PASS.
- [ ] **Step 5: Commit** `feat: MIDI-assignable canceler controls`

### Task 5: Voice dialog and voice labels in the UI

**Files:**
- Modify: `organizer/ui/dialogs/voice_dialog.py`, `organizer/ui/panels/voices_panel.py` (`_add_voice`, `_edit_voice`, `_update_voice`, labels), `organizer/ui/widgets/generals_matrix.py:261,273`, `organizer/ui/widgets/crescendo_matrix.py:196,201`, `organizer/ui/panels/console_panel.py:316`, and any other UI `voice.name` used as a label (`grep -rn "voice.name" organizer/ui`)
- Test: `tests/test_main_window_smoke.py` or a new `tests/test_voice_dialog.py`

**Interfaces:**
- Consumes: Tasks 1–2.
- Produces: `VoiceDialog(voice: Voice | None = None, parent=None)` with `name_input: QLineEdit`, `type_input: QComboBox` (items in `VoiceType` order, labels from `VOICE_TYPE_LABELS`, `itemData` = `VoiceType`) and `footage_input: QLineEdit` (placeholder `e.g. 8 or 2 2/3`). `get_values() -> tuple[str, VoiceType, str | None]` raises `ValueError` for an empty name or bad footage (message shown by the caller, as today). Object names: `voice-name`, `voice-type`, `voice-footage`.

- [ ] **Step 1: Failing tests:** filling the dialog with ("Trompete", Reed, "8") → `get_values() == ("Trompete", VoiceType.REED, "8")`; footage "IV" → `ValueError`; an edit dialog prefilled from a voice shows its type and footage; in the Registers tab the voice toggle text is `"Trompete 8'"` and the rows follow sort order.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement; replace label uses with `voice_label`.
- [ ] **Step 4:** `python -m pytest`. Expected: all PASS.
- [ ] **Step 5: Commit** `feat: voice dialog with type and footage; footage labels`

### Task 6: Registers tab canceler controls

**Files:**
- Modify: `organizer/ui/panels/voices_panel.py` (`_render_voices`, `_voice_row`, `_sync_voice_toggles`), `organizer/ui/main_window.py` (toggle registries reset, plus the refresh after MIDI-applied changes if it dispatches by control kind around `:400-445`)
- Test: `tests/test_cancelers_ui.py`

**Interfaces:**
- Consumes: Tasks 3–4 (`canceler_state`, `set_canceler`, canceler control IDs), existing `_make_midi_assignable(widget, control_id, label)`, `_perform`.
- Produces:
  - Above the keyboard groups: `QCheckBox("Reeds off")` / `QCheckBox("Mixtures off")`, object names `canceler-general-reed` / `canceler-general-mixture`.
  - At the top of each keyboard group: the same pair, object names `canceler-reed` / `canceler-mixture`.
  - All four kinds are made MIDI-assignable via `_make_midi_assignable` with labels like `"Great: Reeds off"` / `"General: Reeds off"`.
  - Per voice row: disabled `QCheckBox("Reed cancelled")` / `QCheckBox("Mixture cancelled")`, checked when `voice.cancelled` and the type is reed/mixture respectively. They are stored in `self._reed_cancelled_toggles` / `self._mixture_cancelled_toggles: dict[int, list[QCheckBox]]` and updated by `_sync_voice_toggles`.
  - A canceler checkbox toggle calls `organ_service.set_canceler`, then re-syncs all voices' cancelled boxes. MIDI-applied canceler changes refresh the same way.

- [ ] **Step 1: Failing tests** (offscreen `MainWindow`, as in `tests/test_main_window_smoke.py`): the four object names exist; checking the Great "Reeds off" box → `canceler_state("reed", great) is True`, the reed voice's "Reed cancelled" box is checked and disabled, and its hand toggle is unchanged; the general box affects voices on every keyboard.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** `python -m pytest`. Expected: all PASS.
- [ ] **Step 5: Commit** `feat: canceler controls in Registers tab`

### Task 7: Console canceler switches and indicators

**Files:**
- Modify: `organizer/ui/panels/console_panel.py` (`_console_build`, `_console_build_voices`, `_console_refresh`, `_console_fingerprint`)
- Test: `tests/test_console_tab.py`

**Interfaces:**
- Consumes: Tasks 3–4, `ConsoleToggle(label, kind, general_count)` with `set_checked` / `clicked_toggle` / `indicators.set_states(reed, mixture, crescendo, generals, hints)`.
- Produces:
  - A row widget `console-cancelers-general`, inserted between `_console_build_couplers` and `_console_build_voices` in `_console_build`, with two `ConsoleToggle`s ("Reeds off", "Mixtures off"; object names `console-canceler-general-reed` / `-mixture`).
  - In each voice group, directly under the header and above the grid: a row with that keyboard's two `ConsoleToggle`s (`console-canceler-reed` / `console-canceler-mixture`).
  - Stored in `self._console_canceler_toggles: dict[tuple[str, str], ConsoleToggle]` keyed by `(kind, scope)`.
  - `_console_refresh` sets canceler toggles from `canceler_state` and voice indicators `reed = voice.cancelled and type is REED`, `mixture = voice.cancelled and type is MIXTURE`.
  - The fingerprint includes `(voice_id, name, voice_type, footage)` per voice so label/order changes rebuild.
  - Toggling uses the same `set_canceler` path as the Registers tab, then `_console_refresh()`.

- [ ] **Step 1: Failing tests:** the general row sits between couplers and voices (index order in the root layout); a group's canceler row is above its voice grid; clicking the Great "Reeds off" console toggle engages it and lights the reed voice's `indicators.reed`, not `mixture`; the voice toggle's checked state stays `voice.enabled`.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** `python -m pytest`. Expected: all PASS.
- [ ] **Step 5: Commit** `feat: canceler switches and indicators in Console`

### Task 8: Documentation

**Files:**
- Modify: `README.md` (voice dialog, display/sort, canceler behaviour), `CLAUDE.md` (Protocol conventions: `Voice.is_enabled` includes `cancelled`; canceler sounding changes are host-only and unconfirmed via `EngineAdapter.send_host`; canceler controls never route to the host; `OrganState.refresh_cancellations`)

- [ ] **Step 1:** Write the doc changes.
- [ ] **Step 2:** `python -m pytest`. Expected: all PASS.
- [ ] **Step 3: Commit** `docs: voice types and cancelers`
