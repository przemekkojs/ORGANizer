"""Message types of MIDI assignments: model, storage and validation."""
import json
from types import SimpleNamespace

import pytest

from organizer.models import (
    MidiControlAssignment,
    SwitchOutput,
    midi_control_id,
)
from organizer.services.organ_service import OrganService


@pytest.fixture
def organ(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    keyboard = service.add_keyboard("Great", "Manual", "great")
    voice = service.add_voice(keyboard.object_id, "Principal")
    swell = service.add_controller("Swell", "Box", "dev", 11)
    return SimpleNamespace(
        service=service,
        keyboard=keyboard,
        voice=voice,
        swell=swell,
        state=service.state,
        set_midi_assignment=service.set_midi_assignment,
        voice_control=midi_control_id("voice", voice.voice_id),
        tremolo=midi_control_id("tremolo", keyboard.object_id),
        reed=midi_control_id("canceler", "reed", keyboard.object_id),
    )


def _typed(switch_type="cc", channel=None, note=None, devices=("a",), **fields):
    if switch_type == "momentary-sysex":
        fields.setdefault("sysex", "f0 01 f7")
    else:
        fields.setdefault("input_channel", 1)
        fields.setdefault("number", 20)
    return MidiControlAssignment(
        channel, note, None if devices is None else list(devices),
        type=switch_type, **fields,
    )


def test_default_assignment_is_saved_as_before():
    saved = MidiControlAssignment(2, 60, ["a"]).to_dict()
    assert saved == {
        "channel": 2, "note": 60, "device_ids": ["a"], "host_confirms": False}
    assert list(saved) == ["channel", "note", "device_ids", "host_confirms"]


def test_plain_and_host_note_properties():
    plain = MidiControlAssignment(2, 60)
    assert plain.is_plain and plain.has_host_note
    assert not MidiControlAssignment(2, 60, output=SwitchOutput("none")).is_plain
    typed = _typed()
    assert not typed.is_plain and not typed.has_host_note


@pytest.mark.parametrize("assignment", [
    MidiControlAssignment(None, None, ["a"], type="momentary-nrpn", input_channel=3,
                          number=9000, output=SwitchOutput("note", 1, 40)),
    MidiControlAssignment(2, 61, ["a"], type="momentary-sysex", sysex="f0 7d 01 f7"),
    MidiControlAssignment(2, 62, None, output=SwitchOutput("nrpn", 4, 16383)),
    MidiControlAssignment(None, None, ["a"], type="toggle-program", input_channel=16,
                          number=127, output=SwitchOutput("none")),
])
def test_round_trip_of_a_typed_assignment(organ, assignment):
    organ.set_midi_assignment(organ.tremolo, assignment)
    stored = json.loads(json.dumps(organ.state.to_dict()))
    loaded = type(organ.state).from_dict(stored)
    assert loaded.midi_assignments[organ.tremolo] == assignment


@pytest.mark.parametrize("bad", [
    dict(channel=1, note=1, type="nope"),
    dict(channel=None, note=None),
    dict(channel=None, note=None, type="cc", input_channel=1),
    dict(channel=None, note=None, type="cc", input_channel=1, number=128),
    dict(channel=None, note=None, type="momentary-sysex", sysex="f0 01"),
    dict(channel=1, note=None, type="cc", input_channel=1, number=1),
    dict(channel=None, note=1, type="cc", input_channel=1, number=1),
    dict(channel=17, note=1),
    dict(channel=1, note=True),
    dict(channel=1, note=1, number=1),
    dict(channel=None, note=None, type="cc", input_channel=0, number=1),
    dict(channel=None, note=None, type="cc", input_channel=True, number=1),
    dict(channel=None, note=None, type="cc", input_channel=1, number=False),
    dict(channel=None, note=None, type="momentary-note", input_channel=1, number=128),
    dict(channel=None, note=None, type="nrpn", input_channel=1, number=16384),
    dict(channel=None, note=None, type="cc", input_channel=1, number=98),
    dict(channel=None, note=None, type="momentary-cc", input_channel=1, number=99),
    dict(channel=None, note=None, type="alternating-cc", input_channel=1, number=99),
    dict(channel=None, note=None, type="momentary-sysex"),
    dict(channel=None, note=None, type="momentary-sysex", sysex="F0 01 F7"),
    dict(channel=None, note=None, type="momentary-sysex", sysex="f0 90 f7"),
    dict(channel=1, note=1, output=SwitchOutput("cc", 1, 1)),
    dict(channel=1, note=1, output=SwitchOutput("note", 17, 1)),
    dict(channel=1, note=1, output=SwitchOutput("note", 1, 128)),
    dict(channel=1, note=1, output=SwitchOutput("nrpn", 1, 16384)),
    dict(channel=1, note=1, output=SwitchOutput("nrpn", True, 1)),
])
def test_invalid_assignments_are_refused(organ, bad):
    with pytest.raises(ValueError):
        organ.set_midi_assignment(organ.tremolo, MidiControlAssignment(**bad))
    assert organ.tremolo not in organ.state.midi_assignments


@pytest.mark.parametrize("item", [
    {"channel": None, "note": None},
    {"channel": 1, "note": 1, "type": None},
    {"channel": None, "note": None, "type": "cc", "input_channel": 1, "number": 99},
    {"channel": 1, "note": 1, "output": "none"},
    {"channel": 1, "note": 1, "output": {"kind": "note", "channel": 1, "number": 200}},
])
def test_loader_refuses_invalid_fields(organ, item):
    data = organ.state.to_dict()
    data["midi_assignments"] = {organ.tremolo: item}
    with pytest.raises(ValueError):
        type(organ.state).from_dict(data)


def test_cc_switch_may_not_use_a_swell_cc_of_the_same_device(organ):
    for devices in (["dev"], None):
        with pytest.raises(ValueError, match="Box"):
            organ.set_midi_assignment(
                organ.tremolo, _typed(devices=devices, input_channel=9, number=11))
    organ.set_midi_assignment(
        organ.tremolo, _typed(devices=["other"], input_channel=9, number=11))


@pytest.mark.parametrize("switch_type", ["nrpn", "momentary-nrpn"])
@pytest.mark.parametrize("swell_cc", [99, 98, 6, 38])
def test_nrpn_switch_is_refused_beside_a_swell_on_an_nrpn_cc(organ, switch_type, swell_cc):
    organ.service.update_controller("Swell", organ.swell.object_id, cc=swell_cc)
    with pytest.raises(ValueError):
        organ.set_midi_assignment(
            organ.tremolo, _typed(switch_type, devices=["dev"]))
    organ.set_midi_assignment(organ.tremolo, _typed(switch_type, devices=["other"]))


@pytest.mark.parametrize("kind", ["Crescendo", "General Swell"])
def test_other_pedals_reserve_their_cc_too(organ, kind):
    if kind == "Crescendo":
        organ.service.add_controller(kind, "Roll", "dev", 4)
    else:
        organ.service.add_general_swell("All", "dev", 4)
    with pytest.raises(ValueError):
        organ.set_midi_assignment(organ.tremolo, _typed(devices=["dev"], number=4))


@pytest.mark.parametrize("first, second", [
    (MidiControlAssignment(1, 20, ["a"]), _typed("momentary-note")),
    (_typed("momentary-note"), _typed("alternating-note")),
    (_typed("cc"), _typed("momentary-cc")),
    (_typed("nrpn"), _typed("momentary-nrpn")),
    (_typed("momentary-program"), _typed("toggle-program")),
    (_typed("momentary-sysex"), _typed("momentary-sysex")),
    (_typed("cc", 2, 60), _typed("cc", 2, 60, number=21)),
    (MidiControlAssignment(2, 60, ["a"]), _typed("cc", 2, 60)),
])
def test_shared_input_or_host_note_is_refused(organ, first, second):
    organ.set_midi_assignment(organ.tremolo, first)
    with pytest.raises(ValueError, match="already assigned"):
        organ.set_midi_assignment(organ.reed, second)
    second.device_ids = ["b"]
    organ.set_midi_assignment(organ.reed, second)


def test_different_message_families_do_not_collide(organ):
    organ.set_midi_assignment(organ.tremolo, _typed("cc"))
    organ.set_midi_assignment(organ.reed, _typed("nrpn"))
    organ.set_midi_assignment(
        midi_control_id("combination", "trigger"), _typed("momentary-program"))
    organ.set_midi_assignment(
        midi_control_id("combination", "reset"), _typed("momentary-note"))


@pytest.mark.parametrize("switch_type", ["momentary-note", "alternating-note"])
def test_protocol_keys_are_reserved_for_host_and_input_notes(organ, switch_type):
    channel, note = organ.voice.midi_channel, organ.voice.midi_note
    on_input = _typed(switch_type, input_channel=channel, number=note)
    on_host = _typed("cc", channel, note)
    for assignment in (on_input, on_host):
        with pytest.raises(ValueError, match="reserved"):
            organ.set_midi_assignment(organ.tremolo, assignment)
    organ.set_midi_assignment(organ.voice_control, on_input)
    organ.set_midi_assignment(organ.voice_control, on_host)


def test_a_cc_number_equal_to_a_protocol_note_is_allowed(organ):
    organ.set_midi_assignment(
        organ.tremolo,
        _typed("cc", input_channel=organ.voice.midi_channel,
               number=organ.voice.midi_note),
    )
