"""The assignment dialog and Detect for the MIDI message types."""
import time

import pytest
from PySide6.QtWidgets import QComboBox, QLabel, QSpinBox

from midi.device import MidiDeviceInfo
from midi.switches import SWITCH_TYPES, SwitchDecoder
from organizer.models import MidiControlAssignment, SwitchOutput, midi_control_id
from organizer.services.midi_components.helpers import matches_scan
from organizer.ui.dialogs import midi_assignment_dialog as dialog_module
from organizer.ui.dialogs.midi_assignment_dialog import MidiAssignmentDialog
from tests.test_midi_assignments import _controller_setup

INFO = MidiDeviceInfo(
    "controller-a", "Controller A", "Controller A", "Controller A", 0, 0
)
LABELS = [
    "Note on/off", "CC on/off", "NRPN on/off", "Momentary: note",
    "Momentary: CC", "Momentary: NRPN", "Momentary: program change",
    "Momentary: constant SysEx", "Alternating note on/off",
    "Alternating CC 127/0",
    "Toggling program change (Johannus, Makin, Wyvern)",
]
NOTE = [0x92, 61, 100]
CC = [0xB2, 20, 127]
NRPN = [0xB2, 99, 70, 0xB2, 98, 40, 0xB2, 6, 127]  # 70 * 128 + 40 = 9000
PROGRAM = [0xC2, 5]
SYSEX = [0xF0, 0x7D, 0x01, 0xF7]


@pytest.fixture
def setup(tmp_path):
    result = _controller_setup(tmp_path)
    result.control_id = midi_control_id("voice", result.voice.voice_id)
    yield result
    result.midi.cancel_automatic_scan()
    result.midi.shutdown()


@pytest.fixture
def make(setup):
    def build(assignment=None, control_id=None):
        return MidiAssignmentDialog(
            control_id or setup.control_id, "Principal", assignment, setup.midi
        )

    return build


@pytest.fixture
def dialog(make):
    return make()


def _detect(dialog, message):
    dialog._assignment_scan_result(dialog.control_id, INFO, list(message))


def _type(dialog):
    return dialog.findChild(QComboBox, "midi-assignment-type")


def _choose(dialog, type_id):
    combo = _type(dialog)
    combo.setCurrentIndex(combo.findData(type_id))


def _choose_output(dialog, text):
    combo = dialog.findChild(QComboBox, "midi-assignment-output")
    combo.setCurrentIndex(combo.findText(text))


def test_type_list_has_the_labels_in_switch_type_order(dialog):
    combo = _type(dialog)
    assert [combo.itemText(i) for i in range(combo.count())] == LABELS
    assert [combo.itemData(i) for i in range(combo.count())] == list(SWITCH_TYPES)
    output = dialog.findChild(QComboBox, "midi-assignment-output")
    assert [output.itemText(i) for i in range(output.count())] == [
        "Same as input", "Note on/off", "NRPN on/off", "None"]


@pytest.mark.parametrize("message, expected", [
    (NOTE, MidiControlAssignment(3, 61)),
    (CC, MidiControlAssignment(None, None, type="cc", input_channel=3, number=20)),
    (NRPN, MidiControlAssignment(
        None, None, type="nrpn", input_channel=3, number=9000)),
    (PROGRAM, MidiControlAssignment(
        None, None, type="momentary-program", input_channel=3, number=5)),
    (SYSEX, MidiControlAssignment(
        None, None, type="momentary-sysex", sysex="f0 7d 01 f7")),
])
def test_detect_fills_each_kind(dialog, message, expected):
    _detect(dialog, message)
    assert _type(dialog).currentData() == expected.type
    assert dialog.assignment() == expected
    assert "Controller A" in dialog.detected_label.text()
    dialog.assignment().validate()


@pytest.mark.parametrize("behaviour, message", [
    ("momentary-note", NOTE),
    ("alternating-note", NOTE),
    ("momentary-cc", CC),
    ("alternating-cc", CC),
    ("momentary-nrpn", NRPN),
    ("toggle-program", PROGRAM),
])
def test_detect_keeps_a_behaviour_of_the_same_kind(make, behaviour, message):
    existing = MidiControlAssignment(
        None, None, type=behaviour, input_channel=1, number=1)
    dialog = make(existing)
    _detect(dialog, message)
    assert _type(dialog).currentData() == behaviour
    assert dialog.assignment().type == behaviour


def test_detect_of_another_kind_picks_its_default_type(make):
    dialog = make(MidiControlAssignment(
        None, None, type="momentary-cc", input_channel=1, number=1))
    _detect(dialog, PROGRAM)
    assert dialog.assignment().type == "momentary-program"


@pytest.mark.parametrize("detect_first", [False, True])
def test_changing_the_type_keeps_the_old_note_as_host_note(make, detect_first):
    dialog = make(MidiControlAssignment(4, 30))
    if not detect_first:
        _choose(dialog, "momentary-program")
    _detect(dialog, [0xC0, 5])
    saved = dialog.assignment()
    assert (saved.channel, saved.note) == (4, 30)
    assert saved.type == "momentary-program"
    assert (saved.input_channel, saved.number) == (1, 5)
    label = dialog.findChild(QLabel, "midi-host-note")
    assert not label.isHidden()
    assert "4" in label.text() and "30" in label.text()


def test_note_behaviour_of_a_note_assignment_needs_no_scan(make):
    dialog = make(MidiControlAssignment(4, 30))
    _choose(dialog, "momentary-note")
    saved = dialog.assignment()
    assert (saved.channel, saved.note, saved.input_channel, saved.number) == (
        4, 30, 4, 30)
    _choose(dialog, "note")
    assert dialog.assignment() == MidiControlAssignment(4, 30)


def test_going_back_to_note_restores_the_host_note(make):
    dialog = make(MidiControlAssignment(
        4, 30, type="momentary-cc", input_channel=1, number=20))
    _choose(dialog, "note")
    assert dialog.assignment() == MidiControlAssignment(4, 30)


@pytest.mark.parametrize("stored", [
    MidiControlAssignment(4, 30),
    MidiControlAssignment(
        4, 30, type="momentary-cc", input_channel=1, number=20),
])
@pytest.mark.parametrize("detect_first", [False, True])
def test_a_detected_note_never_replaces_the_host_note(
    make, stored, detect_first
):
    dialog = make(stored)
    if not detect_first:
        _choose(dialog, "momentary-note")
    _detect(dialog, NOTE)
    _choose(dialog, "momentary-note")
    saved = dialog.assignment()
    assert (saved.channel, saved.note) == (4, 30)
    assert (saved.input_channel, saved.number) == (3, 61)
    assert "note 30" in dialog.findChild(QLabel, "midi-host-note").text()


@pytest.mark.parametrize("stored", [
    MidiControlAssignment(4, 30),
    MidiControlAssignment(
        4, 30, type="momentary-cc", input_channel=1, number=20),
])
def test_a_note_assignment_saves_the_newly_detected_note(make, stored):
    dialog = make(stored)
    _detect(dialog, NOTE)
    _choose(dialog, "note")
    assert dialog.assignment() == MidiControlAssignment(3, 61)


def test_a_new_assignment_has_no_host_note(dialog):
    _detect(dialog, NOTE)
    _choose(dialog, "momentary-note")
    saved = dialog.assignment()
    assert (saved.channel, saved.note) == (None, None)
    assert dialog.findChild(QLabel, "midi-host-note").isHidden()


@pytest.mark.parametrize("existing", [
    MidiControlAssignment(2, 60, ["controller-a"]),
    MidiControlAssignment(2, 60, None, host_confirms=True),
    MidiControlAssignment(2, 62, None, output=SwitchOutput("nrpn", 4, 16383)),
    MidiControlAssignment(2, 62, None, output=SwitchOutput("none")),
    MidiControlAssignment(2, 63, None, output=SwitchOutput("none", 3, 7)),
    MidiControlAssignment(
        None, None, ["controller-a"], type="momentary-nrpn", input_channel=3,
        number=9000, output=SwitchOutput("note", 5, 40)),
    MidiControlAssignment(
        2, 61, ["controller-a"], True, type="momentary-sysex",
        sysex="f0 7d 01 f7"),
    MidiControlAssignment(
        None, None, None, type="toggle-program", input_channel=16, number=127),
])
def test_saving_an_untouched_dialog_keeps_the_assignment(make, existing):
    dialog = make(existing)
    assert dialog.assignment() == existing
    assert dialog.assignment().to_dict() == existing.to_dict()


def test_default_assignment_is_saved_as_today(dialog):
    _detect(dialog, NOTE)
    saved = dialog.assignment().to_dict()
    assert saved == {
        "channel": 3, "note": 61, "device_ids": None, "host_confirms": False}
    assert list(saved) == ["channel", "note", "device_ids", "host_confirms"]


def test_host_confirmation_is_disabled_but_kept_for_typed_assignments(make):
    dialog = make(MidiControlAssignment(2, 60, None, host_confirms=True))
    box = dialog.host_confirms_checkbox
    assert box.isEnabled()
    _choose(dialog, "momentary-note")
    assert not box.isEnabled() and box.isChecked()
    assert dialog.assignment().host_confirms is True
    _choose(dialog, "note")
    assert box.isEnabled() and box.isChecked()


def test_output_channel_and_number_only_for_note_and_nrpn(dialog):
    channel = dialog.findChild(QSpinBox, "midi-output-channel")
    number = dialog.findChild(QSpinBox, "midi-output-number")
    for text, shown, highest in [
        ("Same as input", False, None), ("Note on/off", True, 127),
        ("NRPN on/off", True, 16383), ("None", False, None),
    ]:
        _choose_output(dialog, text)
        assert channel.isHidden() is not shown
        assert number.isHidden() is not shown
        if shown:
            assert (number.minimum(), number.maximum()) == (0, highest)
            assert (channel.minimum(), channel.maximum()) == (1, 16)


def test_output_is_saved(dialog):
    _detect(dialog, SYSEX)
    _choose_output(dialog, "Note on/off")
    dialog.findChild(QSpinBox, "midi-output-channel").setValue(5)
    dialog.findChild(QSpinBox, "midi-output-number").setValue(40)
    assert dialog.assignment().output == SwitchOutput("note", 5, 40)
    _choose_output(dialog, "None")
    assert dialog.assignment().output.kind == "none"
    dialog.assignment().validate()
    _choose_output(dialog, "NRPN on/off")
    dialog.findChild(QSpinBox, "midi-output-number").setValue(9000)
    _choose_output(dialog, "None")
    dialog.assignment().validate()
    _choose_output(dialog, "Same as input")
    assert dialog.assignment().output is None


def test_save_needs_an_input_of_the_chosen_kind(dialog, monkeypatch):
    warnings = []
    monkeypatch.setattr(
        dialog_module, "show_warning", lambda *args: warnings.append(args))
    _detect(dialog, NOTE)
    _choose(dialog, "momentary-program")
    assert dialog.assignment() is None
    dialog._save_assignment()
    assert len(warnings) == 1 and "program change" in warnings[0][2]
    assert dialog.result() == 0


def test_cancel_after_clear_still_returns_none(make):
    dialog = make(MidiControlAssignment(
        None, None, type="momentary-cc", input_channel=1, number=20))
    dialog._clear_assignment()
    assert dialog.assignment() is None


# -- Detect -------------------------------------------------------------------


@pytest.mark.parametrize("message", [NOTE, CC, [0xB2, 20, 0], PROGRAM, SYSEX])
def test_scan_reports_switch_messages(message):
    assert matches_scan(message, "switch", SwitchDecoder()) == message


@pytest.mark.parametrize("message", [
    [], [0x82, 61, 0], [0x92, 61, 0], [0xB0, 11, 64], [0xB0, 99, 1],
    [0xB0, 98, 1], [0xF8], [0xFE], [0xE0, 0, 64], [0xD0, 5], [0xF0, 1],
])
def test_scan_ignores_other_messages(message):
    assert not matches_scan(message, "switch", SwitchDecoder())


def test_scan_ignores_a_pedal_value_and_waits_for_a_full_nrpn():
    decoder = SwitchDecoder()
    reported = [
        matches_scan(message, "switch", decoder)
        for message in (
            [0xB2, 11, 64], [0xB2, 99, 70], [0xB2, 98, 40], [0xB2, 6, 127],
            [0xB2, 38, 0],
        )
    ]
    assert [item for item in reported if item] == [NRPN]


@pytest.mark.parametrize("kind, message, matches", [
    ("any", PROGRAM, True), ("any", [], False),
    ("cc", [0xB0, 11, 64], True), ("cc", NOTE, False),
    ("note", [0x82, 61, 0], True), ("note", PROGRAM, False),
])
def test_other_scan_kinds_are_unchanged(kind, message, matches):
    assert bool(matches_scan(message, kind)) is matches


def _scan(setup, fires):
    """Scans, sends ``fires`` [(port name, message)] and returns the results."""
    results = []
    setup.midi.assignment_scan_result.connect(lambda *r: results.append(r))
    assert setup.midi.scan_for_control_assignment(setup.control_id)
    names = {name for name, _message in fires}
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline and not all(
        setup.rtmidi.inputs_opened_on(name)
        and all(p.callback for p in setup.rtmidi.inputs_opened_on(name))
        for name in names
    ):
        time.sleep(0.005)
    ports = {name: setup.rtmidi.inputs_opened_on(name) for name in names}
    for name, message in fires:
        assert ports[name][-1].ignored_types["sysex"] is False
        if ports[name][-1].callback is not None:
            ports[name][-1].fire(message)
    deadline = time.monotonic() + 2
    while not results and time.monotonic() < deadline:
        setup.app.processEvents()
        time.sleep(0.005)
    return results


def test_scanner_keeps_one_decoder_per_endpoint(setup):
    statuses = []
    setup.midi.status_changed.connect(statuses.append)
    a, b = "Controller A", "Controller B"
    results = _scan(setup, [
        (a, [0xB2, 99, 70]), (b, [0xB2, 99, 1]), (b, [0xB2, 98, 1]),
        (a, [0xB2, 11, 64]), (a, [0xB2, 98, 40]), (a, [0xB2, 6, 127]),
        (b, [0xB2, 6, 127]),
    ])
    assert [(r[1].name, r[2]) for r in results] == [(a, NRPN)]
    assert statuses[-1] == f"Detected MIDI NRPN from {a}"


@pytest.mark.parametrize("message, name", [
    (PROGRAM, "program change"), (SYSEX, "SysEx"), (CC, "CC"), (NOTE, "note"),
])
def test_dialog_scan_end_to_end(setup, dialog, message, name):
    statuses = []
    setup.midi.status_changed.connect(statuses.append)
    results = _scan(setup, [("Controller A", message)])
    assert len(results) == 1
    assert dialog.assignment() is not None
    assert statuses[-1] == f"Detected MIDI {name} from Controller A"


def test_service_refusals_reach_the_caller(setup, dialog):
    setup.organ.add_controller("Swell", "Box", "controller-a", 11)
    _detect(dialog, [0xB0, 11, 127])
    with pytest.raises(ValueError, match="CC 11 is used by Box"):
        setup.organ.set_midi_assignment(setup.control_id, dialog.assignment())


@pytest.mark.parametrize("messages, expected", [
    # a pedal: its end values follow a value in between
    ([[0xB0, 11, 64], [0xB0, 11, 127], CC], CC),
    ([[0xB0, 11, 3], [0xB1, 11, 0], CC], CC),
    # bank select before a program change
    ([[0xB0, 0, 0], [0xB0, 32, 0], PROGRAM], PROGRAM),
    ([[0xB0, 0, 127], [0xB0, 32, 127], PROGRAM], PROGRAM),
    # an NRPN value in between
    ([[0xB2, 99, 70], [0xB2, 98, 40], [0xB2, 6, 64], [0xB2, 6, 127]], NRPN),
])
def test_scan_skips_pedals_and_bank_select(messages, expected):
    decoder, ignored = SwitchDecoder(), set()
    reported = [
        matches_scan(message, "switch", decoder, ignored)
        for message in messages
    ]
    assert [item for item in reported if item] == [expected]


@pytest.mark.parametrize("kind", ["Swell", "Crescendo", "General Swell"])
def test_scan_skips_the_pedals_of_the_device(setup, kind):
    if kind == "General Swell":
        setup.organ.add_general_swell("All", "controller-a", 11)
    else:
        setup.organ.add_controller(kind, "Box", "controller-a", 11)
    a, b = "Controller A", "Controller B"
    results = _scan(setup, [(a, [0xB0, 11, 127]), (a, [0xB0, 11, 0]),
                            (a, PROGRAM)])
    assert [(r[1].name, r[2]) for r in results] == [(a, PROGRAM)]
    # the same CC of another device is not that pedal
    results = _scan(setup, [(b, [0xB0, 11, 127])])
    assert [r[2] for r in results] == [[0xB0, 11, 127]]
