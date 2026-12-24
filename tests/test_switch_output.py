"""MIDI OUT of the assignment message types (``SwitchOutputSync``)."""
from types import SimpleNamespace

import pytest

from organizer.models import (
    COMBINATION_SET_CONTROL_ID,
    MidiControlAssignment,
    SwitchOutput,
    midi_control_id,
)
from organizer.services.midi_components import switch_output
from organizer.services.midi_components.switch_output import (
    HOLD_TIMEOUT,
    SwitchOutputSync,
)
from organizer.services.organ_service import OrganService


class _Requester:
    """Accepts every request and confirms nothing until told to."""

    def request(self, control_id, value, previous):
        return True

    def flush(self, items):
        return [control_id for control_id, _value, _previous in items]


@pytest.fixture
def rig(tmp_path):
    organ = OrganService(tmp_path / "organizer.json")
    keyboard = organ.add_keyboard("Great", "Manual", "great")
    voice = organ.add_voice(keyboard.object_id, "Principal")
    general = organ.create_general("Full")
    r = SimpleNamespace(
        organ=organ, keyboard=keyboard, voice=voice, general=general,
        voice_control=midi_control_id("voice", voice.voice_id),
        sent=[], echoes=[], connected=True, now=100.0,
    )

    def send(device_id, message):
        if not r.connected:
            return False
        r.sent.append(list(message))
        return True

    r.sync = SwitchOutputSync(
        organ, send,
        lambda device_id, message: r.echoes.append((device_id, list(message))),
        clock=lambda: r.now,
    )

    def assign(switch_type, control_id=None, devices=("a",), **fields):
        if switch_type == "momentary-sysex":
            fields.setdefault("sysex", "f0 01 f7")
        elif switch_type != "note":
            fields.setdefault("input_channel", 1)
            fields.setdefault("number", 20)
        channel, note = fields.pop("host", (None, None))
        organ.set_midi_assignment(
            control_id or r.voice_control,
            MidiControlAssignment(
                channel, note, None if devices is None else list(devices),
                type=switch_type, **fields))

    def tick():
        r.sync.sync()
        out, r.sent = r.sent, []
        return out

    def enable(enabled=True):
        organ.set_voice_enabled(voice.voice_id, enabled)

    r.assign, r.tick, r.enable = assign, tick, enable
    return r


def test_sync_sends_only_changes(rig):
    rig.assign("cc")
    assert rig.tick() == [[0xB0, 20, 0]]
    assert rig.tick() == []
    rig.enable()
    assert rig.tick() == [[0xB0, 20, 127]]


@pytest.mark.parametrize("switch_type, message", [
    ("momentary-cc", [[0xB0, 20, 127]]),
    ("alternating-cc", [[0xB0, 20, 127]]),
    ("momentary-note", [[0x90, 20, 127]]),
    ("alternating-note", [[0x90, 20, 127]]),
    ("momentary-program", []),
    ("momentary-sysex", []),
])
def test_output_of_each_type(rig, switch_type, message):
    rig.assign(switch_type)
    rig.enable()
    assert rig.tick() == message


def test_nrpn_output_is_three_messages(rig):
    rig.assign("nrpn", number=300)
    rig.enable()
    assert rig.tick() == [[0xB0, 99, 2], [0xB0, 98, 44], [0xB0, 6, 127]]


def test_toggle_tab_is_sent_only_when_it_differs(rig):
    rig.assign("toggle-program", number=5)
    assert rig.tick() == []
    rig.enable()
    assert rig.tick() == [[0xC0, 5]]
    assert rig.tick() == []


def test_toggle_tab_own_press_is_not_answered(rig):
    rig.assign("toggle-program", number=5)
    rig.sync.pressed("a", rig.voice_control)
    rig.enable()
    assert rig.tick() == []


def test_toggle_tab_waits_while_its_press_is_pending(rig):
    rig.assign("toggle-program", number=5)
    rig.organ.set_change_requester(_Requester())
    rig.sync.pressed("a", rig.voice_control)
    rig.enable()
    for _ in range(5):
        assert rig.tick() == []
        rig.now += 0.03
    rig.organ.apply_midi_change(rig.voice_control, 1)
    assert rig.voice.is_enabled
    assert rig.tick() == []


def test_toggle_tab_flips_back_when_the_press_times_out(rig):
    rig.assign("toggle-program", number=5)
    rig.organ.set_change_requester(_Requester())
    rig.sync.pressed("a", rig.voice_control)
    rig.enable()
    assert rig.tick() == []
    rig.organ.midi_change_timed_out(rig.voice_control, 1)
    assert rig.tick() == [[0xC0, 5]]
    assert rig.tick() == []


def test_a_request_that_never_resolves_is_not_waited_for_forever(rig):
    rig.assign("toggle-program", number=5)
    rig.organ.set_change_requester(_Requester())
    rig.sync.pressed("a", rig.voice_control)
    rig.enable()
    rig.now += HOLD_TIMEOUT + 0.1
    assert rig.tick() == [[0xC0, 5]]


def test_toggle_tab_flips_back_under_a_general(rig):
    rig.assign("toggle-program", number=5)
    rig.organ.set_general_active(rig.general.general_id, True)
    rig.sync.pressed("a", rig.voice_control)
    rig.enable()
    assert not rig.voice.is_enabled
    assert rig.tick() == [[0xC0, 5]]


def test_press_that_changes_nothing_resends_the_lamp(rig):
    rig.assign("cc")
    rig.organ.set_general_active(rig.general.general_id, True)
    assert rig.tick() == [[0xB0, 20, 0]]
    rig.sync.pressed("a", rig.voice_control)
    rig.enable()
    assert rig.tick() == [[0xB0, 20, 0]]


def test_lamp_of_a_pending_press_is_sent_once_applied(rig):
    rig.assign("momentary-cc")
    rig.tick()
    rig.organ.set_change_requester(_Requester())
    rig.sync.pressed("a", rig.voice_control)
    rig.enable()
    assert rig.tick() == []  # not the old state in between
    rig.organ.apply_midi_change(rig.voice_control, 1)
    assert rig.tick() == [[0xB0, 20, 127]]


def test_reset_positions_resends_toggle_tabs(rig):
    rig.assign("toggle-program", number=5)
    rig.enable()
    assert rig.tick() == [[0xC0, 5]]
    rig.sync.reset_positions()
    assert rig.tick() == [[0xC0, 5]]


def test_override_note_gives_a_sysex_piston_a_lamp(rig):
    rig.assign("momentary-sysex", output=SwitchOutput("note", 3, 70))
    assert rig.tick() == [[0x82, 70, 0]]
    rig.enable()
    assert rig.tick() == [[0x92, 70, 127]]


@pytest.mark.parametrize("switch_type", ["note", "cc", "toggle-program"])
def test_output_none_sends_nothing(rig, switch_type):
    host = (9, 40) if switch_type == "note" else (None, None)
    rig.assign(switch_type, output=SwitchOutput("none"), host=host)
    rig.enable()
    assert rig.tick() == []


def test_plain_and_any_device_assignments_are_left_alone(rig):
    rig.assign("note", host=(2, 60))
    rig.enable()
    assert rig.tick() == []
    rig.assign("cc", devices=None)
    assert rig.tick() == []


def test_no_output_device_records_nothing(rig):
    forgotten = []
    rig.sync = SwitchOutputSync(
        rig.organ, lambda *_: False, lambda *_: None,
        forget_echo=lambda device, message: forgotten.append(message))
    rig.assign("toggle-program", number=5)
    rig.enable()
    rig.sync.sync()
    assert forgotten == [[0xC0, 5]]
    sent = []
    rig.sync._send = lambda device, message: sent.append(message) or True
    rig.sync.sync()
    assert sent == [[0xC0, 5]]


def test_an_echo_is_expected_for_every_sent_message(rig):
    rig.assign("nrpn", number=300)
    out = rig.tick()
    assert rig.echoes == [("a", message) for message in out]


def test_changed_assignment_is_sent_again(rig):
    rig.assign("cc")
    rig.tick()
    rig.assign("cc", number=21)
    assert rig.tick() == [[0xB0, 21, 0]]


@pytest.mark.parametrize("switch_type, expected", [
    ("cc", [[0xB0, 20, 127], [0xB0, 20, 0]]),
    ("momentary-note", [[0x90, 20, 127], [0x80, 20, 0]]),
    ("momentary-program", []),
    ("toggle-program", []),
])
def test_pulse(rig, switch_type, expected):
    control_id = midi_control_id("combination", "next")
    rig.assign(switch_type, control_id)
    rig.sync.pulse(control_id)
    assert rig.sent == expected
    assert rig.tick() == expected  # nothing more: a button has no state


def test_set_state(rig):
    rig.assign("toggle-program", COMBINATION_SET_CONTROL_ID, number=7)
    rig.sync.set_state(COMBINATION_SET_CONTROL_ID, True)
    rig.sync.set_state(COMBINATION_SET_CONTROL_ID, True)
    assert rig.sent == [[0xC0, 7]]
    rig.sync.pressed("a", COMBINATION_SET_CONTROL_ID)
    rig.sync.set_state(COMBINATION_SET_CONTROL_ID, False)
    assert rig.sent == [[0xC0, 7]]


def test_general_state_is_followed(rig):
    control_id = midi_control_id("general", rig.general.general_id)
    rig.assign("cc", control_id)
    assert rig.tick() == [[0xB0, 20, 0]]
    rig.organ.set_general_active(rig.general.general_id, True)
    assert rig.tick() == [[0xB0, 20, 127]]


def test_sync_does_not_rebuild_lookups_per_assignment(rig, monkeypatch):
    """Run on every UI poll: the cost must not grow with the lookups."""
    calls = {"combination_controls": 0, "owner": 0}
    original = switch_output.combination_controls

    def counted():
        calls["combination_controls"] += 1
        return original()

    def owner(device_id):
        calls["owner"] += 1
        return device_id

    monkeypatch.setattr(switch_output, "combination_controls", counted)
    rig.sync._owner = owner
    for number, control_id in enumerate(
        (rig.voice_control,
         midi_control_id("general", rig.general.general_id),
         midi_control_id("tremolo", rig.keyboard.object_id))
    ):
        rig.assign("cc", control_id, number=20 + number)
    assert len(rig.tick()) == 3
    assert calls["combination_controls"] <= 1
    assert calls["owner"] == 1  # one assigned device, looked up once
