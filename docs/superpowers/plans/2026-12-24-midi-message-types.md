# MIDI Message Types Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every switch assignment gets a selectable MIDI message type with matching MIDI OUT behaviour; the default stays exactly today's.

**Architecture:** A Qt-free codec `midi/switches.py` turns raw messages into switch events and back. The default type ("note", no output override) keeps today's path through the confirming engine; everything else is decoded in `AssignmentFeedback`, and its MIDI OUT is kept in step by one `sync()` diff run from `MidiService.poll_messages`, so every way of changing a control is covered without new notification hooks.

**Tech Stack:** Python 3.11, PySide6, pytest with `tests/fakes.py`.

**Spec:** `docs/superpowers/specs/2026-12-24-tremolo-and-midi-types-design.md`, Part 2.

## Global Constraints

- Type ids, exactly: `note` (default), `cc`, `nrpn`, `momentary-note`, `momentary-cc`, `momentary-nrpn`, `momentary-program`, `momentary-sysex`, `alternating-note`, `alternating-cc`, `toggle-program`.
- On = 127, off = 0 for CC and NRPN; other values are ignored.
- Momentary and toggling types ignore an identical message repeated within 100 ms.
- Echo of unconfirmed feedback is absorbed for `PULSE_ECHO_TIMEOUT` (0.25 s).
- A default assignment is saved byte for byte as today and takes part in confirmation as today.
- `ProfileStore.VERSION` is 9 (8 is taken by Fit). Projects 0a, 0b and stage 2 share this one number.
- `midi/` stays Qt-free. No change to what the host sends or receives.
- Existing tests pass unchanged except version-number assertions.

## Review Focus

1. A console that echoes its lamp: no toggle loop, and the echo never reaches the host port. (Task 5)
2. A momentary note button sends Note Off or Note On velocity 0 on release: one toggle per press. (Task 1)
3. An existing Tremolo assignment used by Hauptwerk is changed to a program change: Hauptwerk still receives the same note. (Task 4)
4. A momentary piston on a keyboard's own device: its message never sounds a pipe or reaches the host. (Task 3)
5. An expression pedal moving during Detect, and NRPN bytes of two devices interleaved: neither produces a wrong assignment. (Tasks 1, 6)

---

### Task 1: Codec

**Files:**
- Create: `midi/switches.py`, `tests/test_switches.py`

**Interfaces (Produces):**

```python
SWITCH_TYPES: tuple[str, ...]          # the 11 ids, in the order above
DEFAULT_TYPE = "note"

@dataclass(frozen=True)
class SwitchEvent:
    kind: str                # "note_on" | "note_off" | "cc" | "nrpn" | "program" | "sysex"
    channel: int | None      # 1-16; None for sysex
    number: int              # note, CC, NRPN 0..16383, program; 0 for sysex
    value: int = 0           # velocity / CC value / NRPN data MSB
    sysex: str = ""          # "f0 .. f7" bytes as lower-case hex pairs joined by spaces

class SwitchDecoder:         # one per device; holds the NRPN selection per channel
    def feed(self, message: list[int]) -> SwitchEvent | None

def decode_bytes(data: list[int]) -> SwitchEvent | None   # a whole sequence (Detect result)
def interpret(switch_type: str, channel: int | None, number: int, sysex: str,
              event: SwitchEvent) -> str | None           # "on" | "off" | "toggle"
def encode(kind: str, channel: int, number: int, on: bool) -> list[list[int]]   # kind "note" | "cc" | "nrpn"
def program_change(channel: int, number: int) -> list[int]
class Debouncer:
    def __init__(self, clock=time.monotonic, window: float = 0.1)
    def accept(self, key: Hashable) -> bool
```

- [ ] **Step 1: Write the failing tests**

```python
def ev(kind, number=10, value=127, channel=1, sysex=""):
    return SwitchEvent(kind, channel, number, value, sysex)

@pytest.mark.parametrize("switch_type,event,expected", [
    ("cc", ev("cc"), "on"), ("cc", ev("cc", value=0), "off"), ("cc", ev("cc", value=64), None),
    ("nrpn", ev("nrpn"), "on"), ("nrpn", ev("nrpn", value=0), "off"),
    ("momentary-note", ev("note_on", value=1), "toggle"),
    ("momentary-note", ev("note_on", value=0), None),
    ("momentary-note", ev("note_off"), None),
    ("momentary-cc", ev("cc"), "toggle"), ("momentary-cc", ev("cc", value=0), None),
    ("momentary-nrpn", ev("nrpn"), "toggle"), ("momentary-nrpn", ev("nrpn", value=0), None),
    ("momentary-program", ev("program", value=0), "toggle"),
    ("toggle-program", ev("program", value=0), "toggle"),
    ("alternating-note", ev("note_on"), "toggle"), ("alternating-note", ev("note_off", value=0), "toggle"),
    ("alternating-cc", ev("cc"), "toggle"), ("alternating-cc", ev("cc", value=0), "toggle"),
    ("alternating-cc", ev("cc", value=5), None),
])
def test_interpret(switch_type, event, expected):
    assert interpret(switch_type, 1, 10, "", event) == expected

def test_other_channel_or_number_is_ignored():
    assert interpret("cc", 2, 10, "", ev("cc")) is None
    assert interpret("cc", 1, 11, "", ev("cc")) is None

def test_sysex_matches_exactly():
    event = SwitchDecoder().feed([0xF0, 0x7D, 0x01, 0xF7])
    assert interpret("momentary-sysex", None, 0, "f0 7d 01 f7", event) == "toggle"
    assert interpret("momentary-sysex", None, 0, "f0 7d 02 f7", event) is None

def test_nrpn_is_assembled_per_decoder():
    first, second = SwitchDecoder(), SwitchDecoder()
    assert first.feed([0xB0, 99, 2]) is None
    assert second.feed([0xB0, 99, 7]) is None
    assert first.feed([0xB0, 98, 5]) is None
    assert first.feed([0xB0, 6, 127]) == SwitchEvent("nrpn", 1, 261, 127)

def test_cc_6_without_a_selection_is_a_plain_cc():
    assert SwitchDecoder().feed([0xB0, 6, 127]) == SwitchEvent("cc", 1, 6, 127)

def test_encode():
    assert encode("cc", 2, 20, True) == [[0xB1, 20, 127]]
    assert encode("note", 1, 60, False) == [[0x80, 60, 0]]
    assert encode("nrpn", 1, 261, True) == [[0xB0, 99, 2], [0xB0, 98, 5], [0xB0, 6, 127]]
    assert program_change(3, 9) == [0xC2, 9]

def test_debouncer():
    now = [0.0]
    d = Debouncer(clock=lambda: now[0])
    assert d.accept("a") and not d.accept("a") and d.accept("b")
    now[0] = 0.11
    assert d.accept("a")
```

- [ ] **Step 2: Run** `python -m pytest tests/test_switches.py -v`. Expected: FAIL, no module.
- [ ] **Step 3: Implement `midi/switches.py`.** NRPN number = CC99 x 128 + CC98; CC 38 after a completed NRPN is ignored; Note On velocity 0 decodes as `note_on` with value 0.
- [ ] **Step 4: Run** the same command. Expected: PASS.
- [ ] **Step 5: Commit** `feat: MIDI switch message codec`

### Task 2: Model, storage, validation

**Files:**
- Modify: `organizer/models/organ_objects.py` (`MidiControlAssignment`, new `SwitchOutput`), `organizer/models/__init__.py`, `organizer/models/serialization.py` (`_read_midi_assignments`), `organizer/services/organ_components/midi_assignments.py` (`set_midi_assignment`), `organizer/services/profile_store.py`
- Test: `tests/test_midi_assignment_types.py`

**Interfaces (Produces):**

```python
@dataclass
class SwitchOutput:
    kind: str                 # "note" | "nrpn" | "none"
    channel: int = 1
    number: int = 0

@dataclass
class MidiControlAssignment:
    channel: int | None       # "note": the input; other types: optional host channel
    note: int | None          # "note": the input; other types: optional host note
    device_ids: list[str] | None = None
    host_confirms: bool = False
    type: str = "note"
    input_channel: int | None = None
    number: int | None = None
    sysex: str | None = None
    output: SwitchOutput | None = None   # None = same as input
    @property
    def is_plain(self) -> bool            # type == "note" and output is None
    @property
    def has_host_note(self) -> bool       # channel and note both set
```

- [ ] **Step 1: Write the failing tests** (build an `OrganService` in `tmp_path` with one keyboard `great`, one voice, one swell on device `dev` with CC 11)

```python
def test_default_assignment_is_saved_as_before():
    assert MidiControlAssignment(2, 60, ["a"]).to_dict() == {
        "channel": 2, "note": 60, "device_ids": ["a"], "host_confirms": False}

def test_round_trip_of_a_typed_assignment(organ):
    a = MidiControlAssignment(None, None, ["a"], type="momentary-nrpn", input_channel=3,
                              number=9000, output=SwitchOutput("note", 1, 40))
    organ.set_midi_assignment(control, a)
    loaded = type(organ.state).from_dict(organ.state.to_dict())
    assert loaded.midi_assignments[control] == a

@pytest.mark.parametrize("bad", [
    dict(channel=1, note=1, type="nope"),
    dict(channel=None, note=None),                                    # plain needs a note
    dict(channel=None, note=None, type="cc", input_channel=1),        # no number
    dict(channel=None, note=None, type="cc", input_channel=1, number=128),
    dict(channel=None, note=None, type="momentary-sysex", sysex="f0 01"),
    dict(channel=1, note=None, type="cc", input_channel=1, number=1), # half a host note
])
def test_invalid_assignments_are_refused(organ, bad): ...  # set_midi_assignment raises ValueError

def test_cc_switch_may_not_use_a_swell_cc_of_the_same_device(organ):
    # ("cc", input_channel=9, number=11, device_ids=["dev"]) raises; the same on ["other"] does not.
    # device_ids=None raises. An "nrpn" switch raises when the swell's CC is 99, 98, 6 or 38.
```

- [ ] **Step 2: Run** `python -m pytest tests/test_midi_assignment_types.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.** `to_dict` adds keys only when not default. The loader validates the same rules as the service. `protocol_key_owner` is checked for the host note and, for note-input types, for the input note. Add profile version 9 if not present and update version assertions.
- [ ] **Step 4: Run** `python -m pytest tests/test_midi_assignment_types.py tests/test_midi_assignments.py tests/test_profiles.py tests/test_profile_golden.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat: store a message type on MIDI assignments`

### Task 3: Filter hook in the driver

**Files:**
- Modify: `midi/driver.py` (`set_message_filter`, `process_device_message`)
- Test: `tests/test_driver.py`

**Interfaces (Produces):** `MidiDriver.set_message_filter(consumes: Callable[[str, list[int]], bool] | None) -> None`. Called on the input thread with the device id and the raw (physical channel) message. `True` means: not sent to the virtual output, not coupled, not reported to the note tap. The router mirror is unaffected. An exception counts as `False`.

- [ ] **Step 1: Write the failing test** (driver set-up as in the neighbouring tests)

```python
def test_filtered_messages_do_not_reach_the_host_or_the_note_tap(...):
    heard = []
    driver.add_virtual_note_listener(lambda *a: heard.append(a))
    driver.set_message_filter(lambda device_id, m: m[1] == 60)
    driver.process_device_message(device_id, [0x90, 60, 100])
    driver.process_device_message(device_id, [0x90, 61, 100])
    assert [m[1] for m in virtual_output_messages] == [61]
    assert [a[1] for a in heard] == [61]
```

- [ ] **Step 2: Run** `python -m pytest tests/test_driver.py -k filtered -v`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `python -m pytest tests/test_driver.py tests/test_router.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat: let the app consume device messages`

### Task 4: Input of the new types

**Files:**
- Modify: `organizer/services/midi_components/assignments.py`, `organizer/services/midi_components/engine_adapter.py` (`build_routes`), `organizer/services/midi_service.py` (install the filter; reset decoders on rescan)
- Test: `tests/test_midi_assignment_types.py`, `tests/test_engine_confirmation.py`

**Interfaces:**
- Consumes: Task 1 codec, Task 2 fields, Task 3 hook.
- Produces: `AssignmentFeedback.consumes(device_id: str, message: list[int]) -> bool` (thread-safe: reads an immutable snapshot of input and output signatures of non-plain assignments, rebuilt on the UI thread when assignments change; includes CC 99/98/6/38 of channels with NRPN signatures). `_emit_assignment_message` keeps its signature.

Rules:
- A program change is two bytes. `_emit_assignment_message`, `matches_scan` and the
  dialog's scan handler all drop messages shorter than three today; the new
  types must be decoded before those checks.
- From a device: assignments of type `note` match on `channel`/`note` as today; others only through `interpret` on their own input. Device authorisation is as today.
- `toggle` becomes `enabled = not organ_service.midi_control_states()[control_id]`. For `combination_controls()` ids, `toggle` and `on` mean a press (`enabled=True`), `off` is ignored.
- From the host (`from_host=True`, and `host_message`): every assignment with `has_host_note` matches it and reads on/off; never a toggle.
- `build_routes`: a non-plain assignment adds no device confirmer. For non-protocol controls it adds a route `{HOST}`, unawaited, only when `host_confirms` and `has_host_note`.

- [ ] **Step 1: Write the failing tests**

```python
def test_momentary_program_toggles_a_voice_on_each_message():
    # assignment type "momentary-program", input_channel 1, number 5, device "a"
    # [0xC0, 5] -> assignment_message_received(..., True, [voice]); apply; advance clock 0.2 s;
    # [0xC0, 5] -> (..., False, [voice])

def test_bounce_within_100ms_toggles_once():
def test_cc_type_sets_state_from_127_and_0():
def test_typed_assignment_does_not_match_its_host_note_from_the_device():
def test_host_note_still_sets_a_typed_general_on_and_off():
def test_combination_button_treats_each_alternating_message_as_a_press():

def test_typed_assignments_add_no_device_confirmer():
    by_key, by_id, _ = build_routes(state_with_momentary_voice_and_general)
    assert by_id[voice_id].confirmers == {"host"}
    assert general_id not in by_id          # no host_confirms

def test_tremolo_keeps_sending_its_host_note_after_a_type_change():
    # tremolo assignment (channel 4, note 30, type "momentary-program"):
    # organ.set_tremolo_enabled(kb, True) -> the virtual output got [0x93, 30, 127]
```

- [ ] **Step 2: Run** `python -m pytest tests/test_midi_assignment_types.py tests/test_engine_confirmation.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.** One `SwitchDecoder` per device id and one `Debouncer` keyed by (device id, event). Debounce applies to `momentary-*` and `toggle-program` only. Check every other reader of `assignment.channel` / `.note` for `None` (`grep -rn "assignment\.\(channel\|note\)" organizer`).
- [ ] **Step 4: Run** `python -m pytest tests/test_midi_assignment_types.py tests/test_engine_confirmation.py tests/test_midi_service.py tests/test_midi_assignments.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat: operate controls with the new message types`

### Task 5: MIDI OUT of the new types

**Files:**
- Create: `organizer/services/midi_components/switch_output.py`, `tests/test_switch_output.py`
- Modify: `organizer/services/midi_components/assignments.py`, `organizer/services/midi_service.py` (`poll_messages`, `pulse_control_output`, `request_control_state`, `reload_profile_devices`, `panic_registers`)

**Interfaces:**
- Consumes: `encode`, `program_change`, assignment fields.
- Produces:

```python
class SwitchOutputSync:
    def __init__(self, organ_service, send: Callable[[str, list[int]], bool],
                 expect_echo: Callable[[str, list[int]], None]) -> None
    def sync(self) -> None                       # send what differs from what was last sent
    def pressed(self, device_id: str, control_id: str) -> None   # call before the change is applied
    def pulse(self, control_id: str) -> None     # action buttons: on then off
    def set_state(self, control_id: str, on: bool) -> None       # Combinations Set mode
    def reset_positions(self) -> None            # profile loaded: tabs assumed off
```

`send` returns `False` when the device has no connected output; nothing is recorded then.

Output per type ("same as input"): `cc`, `momentary-cc`, `alternating-cc` → CC 127/0; `nrpn`, `momentary-nrpn` → NRPN 127/0; `momentary-note`, `alternating-note` → Note On/Off; `momentary-program`, `momentary-sysex` → nothing; `toggle-program` → one program change when the assumed tab position differs from the state. An override (`note`, `nrpn`) replaces this with its channel and number; `none` sends nothing. Plain assignments are not handled here. State is `is_enabled` for voices, couplers and tremolos, otherwise `midi_control_states()`. Assignments for any device (`device_ids is None`) get nothing.

- [ ] **Step 1: Write the failing tests** (`send` records into `sent` and returns True)

```python
def test_sync_sends_only_changes():            # cc voice: sync, sync -> one [0xB0, 20, 0]; enable, sync -> [.., 127]
def test_toggle_tab_is_sent_only_when_it_differs():
    # voice off: sync -> nothing. set_voice_enabled(True); sync -> [[0xC0, 5]]; sync -> nothing new
def test_toggle_tab_own_press_is_not_answered():
    # pressed(dev, voice); set_voice_enabled(True); sync -> nothing
def test_toggle_tab_flips_back_under_a_general():
    # General active without the voice: pressed(); hand state changes, effective stays off; sync -> [[0xC0, 5]]
def test_press_that_changes_nothing_resends_the_lamp():     # cc state type under a General
def test_reset_positions_resends_toggle_tabs():
def test_override_note_gives_a_sysex_piston_a_lamp():
def test_nrpn_output_is_three_messages():
def test_no_output_device_records_nothing():   # send returns False, later True -> message goes out
```

and in `tests/test_midi_assignment_types.py`:

```python
def test_echo_of_typed_feedback_is_absorbed_and_not_forwarded():
    # momentary-cc voice; press; poll; the device echoes the [0xB0, 20, 127] sent to it
    # -> no assignment_message_received, voice stays on, virtual output got no CC 20.
    # The same message 0.3 s later is a real press.
```

- [ ] **Step 2: Run** `python -m pytest tests/test_switch_output.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.** `poll_messages` calls `sync()` after dispatching. The dispatch of Task 4 calls `pressed` before emitting. Echoes are exact-message entries kept for `PULSE_ECHO_TIMEOUT`, consumed before decoding. `pulse_control_output` and `request_control_state` use this class for non-plain assignments. `reload_profile_devices` calls `reset_positions`; verify it runs on every profile load, create, delete and import, and not on a Crescendo config load.
- [ ] **Step 4: Run** `python -m pytest tests/test_switch_output.py tests/test_midi_assignment_types.py tests/test_midi_assignments.py tests/test_panic.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat: keep console lamps and tabs in step for the new types`

### Task 6: Detect and dialog

**Files:**
- Modify: `organizer/services/midi_components/helpers.py` (`matches_scan`, new kind `"switch"`), `organizer/services/midi_components/scanner.py` (one decoder per endpoint), `organizer/services/midi_service.py` (`scan_for_control_assignment`), `organizer/ui/dialogs/midi_assignment_dialog.py`
- Test: `tests/test_midi_assignment_dialog.py`

**Interfaces:**
- Consumes: `SwitchDecoder`, `decode_bytes`, assignment fields.
- Produces: `assignment_scan_result(control_id, info, message)` keeps its signature; `message` is the whole detected sequence (for NRPN the three CC messages concatenated). Widgets: `QComboBox#midi-assignment-type`, `QComboBox#midi-assignment-output` ("Same as input", "Note on/off", "NRPN on/off", "None"), `QSpinBox#midi-output-channel`, `QSpinBox#midi-output-number`, `QLabel#midi-host-note`.

Type labels, in `SWITCH_TYPES` order: "Note on/off", "CC on/off", "NRPN on/off", "Momentary: note", "Momentary: CC", "Momentary: NRPN", "Momentary: program change", "Momentary: constant SysEx", "Alternating note on/off", "Alternating CC 127/0", "Toggling program change (Johannus, Makin, Wyvern)".

Detection: note on (velocity > 0), CC with value 127 or 0, completed NRPN, program change, SysEx. It picks `note`, `cc`, `nrpn`, `momentary-program` or `momentary-sysex`, and keeps the existing type when that is of the same message kind.

- [ ] **Step 1: Write the failing tests**

```python
def test_detect_fills_each_kind(dialog):       # five messages -> type id, channel, number / sysex
def test_detect_keeps_a_behaviour_of_the_same_kind(dialog):    # momentary-cc stays momentary-cc
def test_changing_the_type_keeps_the_old_note_as_host_note(dialog):
    # existing (4, 30) note assignment; choose "momentary-program"; detect [0xC0, 5]
    # -> assignment() has channel 4, note 30, input_channel 1, number 5
def test_host_confirmation_is_disabled_but_kept_for_typed_assignments(dialog):
def test_output_channel_and_number_only_for_note_and_nrpn(dialog):
def test_scan_ignores_a_pedal_value_and_waits_for_a_full_nrpn():
    # matches_scan / scanner: [0xB0, 11, 64] not reported; CC 99, 98, 6 reported once
```

- [ ] **Step 2: Run** `python -m pytest tests/test_midi_assignment_dialog.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.** Wheel-safe inputs (`SafeComboBox`, `SafeSpinBox`). The scanner keeps one `SwitchDecoder` per endpoint.
- [ ] **Step 4: Run** `python -m pytest -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat: choose and detect the message type of an assignment`
