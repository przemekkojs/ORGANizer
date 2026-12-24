"""Message types of MIDI assignments: model, storage and validation."""
import json
import threading
import time
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Slot

from organizer.models import (
    MidiControlAssignment,
    SwitchOutput,
    midi_control_id,
)
from organizer.services.organ_service import OrganService
from organizer.ui.main_window import MainWindow
from tests.test_midi_assignments import (
    _controller_setup,
    _dispatch_assignment,
    _settle,
)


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


# -- input of the new types -------------------------------------------------

HOST_OUT = "ORGANizer-Output"


class _Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


@pytest.fixture
def rig(tmp_path):
    """MidiService with fake controllers a/b/c, a voice and a general."""
    setup = _controller_setup(tmp_path)
    window = setup.window
    window._control_panels = MainWindow._control_panels
    window._refresh = lambda *panels: None
    window._sync_cancelers = lambda: None
    setup.clock = _Clock()
    setup.midi._feedback._clock = setup.clock
    setup.emitted = []
    setup.midi.assignment_message_received.connect(
        lambda device, message, enabled, ids:
            setup.emitted.append((device, enabled, ids)))
    setup.voice_control = midi_control_id("voice", setup.voice.voice_id)
    setup.general_control = midi_control_id("general", setup.general.general_id)

    def assign(control_id, assignment):
        setup.organ.set_midi_assignment(control_id, assignment)
        setup.midi.refresh_engine_routes()

    def send(message, name="a", later=0.2):
        setup.clock.now += later
        setup.midi._emit_assignment_message(f"controller-{name}", list(message))
        _settle(setup.app)

    def fire(message, name="a"):
        setup.devices[name].input_endpoint._port.fire(list(message))
        _settle(setup.app)
        setup.midi.poll_messages()
        _settle(setup.app)

    setup.assign, setup.send, setup.fire = assign, send, fire
    setup.host_sent = lambda: setup.rtmidi.outputs_opened_on(HOST_OUT)[0].sent
    yield setup
    setup.midi.shutdown()


def _switch(switch_type, channel=None, note=None, **fields):
    return _typed(switch_type, channel, note, devices=("controller-a",), **fields)


def test_momentary_program_toggles_a_voice_on_each_message(rig):
    rig.assign(rig.voice_control,
               _switch("momentary-program", input_channel=1, number=5))
    rig.send([0xC0, 5])
    assert rig.emitted[-1] == ("controller-a", True, [rig.voice_control])
    assert rig.voice.enabled
    rig.send([0xC0, 5])
    assert rig.emitted[-1] == ("controller-a", False, [rig.voice_control])
    assert not rig.voice.enabled


def test_bounce_within_100ms_toggles_once(rig):
    rig.assign(rig.voice_control,
               _switch("momentary-program", input_channel=1, number=5))
    rig.send([0xC0, 5])
    rig.send([0xC0, 5], later=0.05)
    assert len(rig.emitted) == 1 and rig.voice.enabled


def test_cc_type_sets_state_from_127_and_0(rig):
    rig.assign(rig.voice_control, _switch("cc"))
    rig.send([0xB0, 20, 127])
    assert rig.voice.enabled
    rig.send([0xB0, 20, 64])
    assert rig.voice.enabled and len(rig.emitted) == 1
    rig.send([0xB0, 20, 127], later=0.01)  # not debounced, and idempotent
    assert rig.voice.enabled
    rig.send([0xB0, 20, 0])
    assert not rig.voice.enabled


def test_nrpn_type_is_assembled_per_device(rig):
    rig.assign(rig.voice_control, _switch("nrpn", number=300))
    for message in ([0xB0, 99, 2], [0xB0, 98, 44], [0xB0, 6, 127]):
        rig.send(message)
    assert rig.voice.enabled


def test_rescan_forgets_a_half_selected_nrpn(rig):
    rig.assign(rig.voice_control, _switch("nrpn", number=300))
    rig.send([0xB0, 99, 2])
    rig.send([0xB0, 98, 44])
    rig.midi.rescan()
    rig.midi._pool.waitForDone(2000)
    _settle(rig.app)
    rig.send([0xB0, 6, 127])
    assert rig.emitted == []


def test_typed_assignment_does_not_match_its_host_note_from_the_device(rig):
    rig.assign(rig.general_control,
               _switch("momentary-program", 1, 40, number=5))
    rig.send([0x90, 40, 100])
    assert rig.emitted == [] and rig.organ.active_general_id is None


def test_host_note_still_sets_a_typed_general_on_and_off(rig):
    # No device sits on logical channel 9 and the host is not awaited.
    rig.assign(rig.general_control,
               _switch("momentary-program", 9, 40, number=5))
    rig.midi._host_message_received([0x98, 40, 100])
    _settle(rig.app)
    assert rig.organ.active_general_id == rig.general.general_id
    rig.midi._host_message_received([0x98, 40, 100])  # never a toggle
    _settle(rig.app)
    assert rig.organ.active_general_id == rig.general.general_id
    rig.midi._host_message_received([0x88, 40, 0])
    _settle(rig.app)
    assert rig.organ.active_general_id is None


@pytest.mark.parametrize("typed", [False, True])
def test_host_note_on_a_custom_note_operates_a_voice(rig, typed):
    # The voice's route is its protocol key, so the engine never sees this.
    if typed:
        rig.assign(rig.voice_control,
                   _switch("momentary-program", 9, 40, number=5))
    else:
        rig.assign(rig.voice_control,
                   MidiControlAssignment(9, 40, ["controller-a"]))
        # A plain host note is heard only through a device on its channel.
        rig.midi.driver._channels["controller-a"] = 9
    rig.midi._host_message_received([0x98, 40, 100])
    _settle(rig.app)
    assert rig.voice.enabled
    rig.midi._host_message_received([0x88, 40, 0])
    _settle(rig.app)
    assert not rig.voice.enabled


def test_combination_button_treats_each_alternating_message_as_a_press(rig):
    control_id = midi_control_id("combination", "next")
    presses = []
    rig.window._combination_actions = {control_id: lambda: presses.append(1)}
    rig.assign(control_id, _switch("alternating-note", number=50))
    rig.send([0x90, 50, 100])
    rig.send([0x80, 50, 0])
    rig.send([0x90, 50, 100])
    assert len(presses) == 3


def test_combination_button_ignores_off(rig):
    control_id = midi_control_id("combination", "next")
    rig.assign(control_id, _switch("cc"))
    rig.send([0xB0, 20, 0])
    assert rig.emitted == []


def test_momentary_set_button_flips_the_set_mode(rig):
    control_id = midi_control_id("combination", "set")
    mode = [False]
    rig.midi.set_combination_set_state(lambda: mode[0])
    rig.window.combination_set_checkbox = SimpleNamespace(
        setChecked=lambda value: mode.__setitem__(0, value))
    rig.assign(control_id, _switch("momentary-program", number=5))
    rig.send([0xC0, 5])
    assert mode == [True]
    rig.send([0xC0, 5])
    assert mode == [False]


def test_combination_pulse_to_a_host_route_is_not_a_new_press(rig):
    rig.connect()
    control_id = midi_control_id("combination", "next")
    presses = []
    rig.window._combination_actions = {control_id: lambda: presses.append(1)}
    rig.assign(control_id, _switch("momentary-program", 9, 41, number=5,
                                   host_confirms=True))
    rig.send([0xC0, 5])
    _settle(rig.app, 0.1)
    assert [m[:2] for m in rig.host_sent()] == [[0x98, 41], [0x88, 41]]
    assert len(presses) == 1


def test_unauthorised_device_is_neither_dispatched_nor_consumed(rig):
    rig.assign(rig.voice_control, _switch("cc"))
    rig.send([0xB0, 20, 127], name="b")
    assert rig.emitted == []
    assert rig.midi._feedback.consumes("controller-a", [0xB0, 20, 127])
    assert not rig.midi._feedback.consumes("controller-b", [0xB0, 20, 127])


def test_filter_consumes_all_traffic_of_a_matched_message(rig):
    keys = midi_control_id("combination", "previous")
    rig.assign(rig.voice_control, _switch("momentary-note", number=36))
    rig.assign(keys, _switch("nrpn", input_channel=2, number=300))
    consumes = rig.midi._feedback.consumes
    for message in ([0x90, 36, 100], [0x80, 36, 0], [0x90, 36, 0],
                    [0xB1, 99, 2], [0xB1, 98, 44], [0xB1, 6, 64],
                    [0xB1, 38, 0]):
        assert consumes("controller-a", message), message
    for message in ([0x90, 37, 100], [0x91, 36, 100], [0xB0, 99, 2],
                    [0xC0, 36], [0xB1, 7, 1]):
        assert not consumes("controller-a", message), message


def test_filter_covers_values_programs_sysex_and_output_override(rig):
    rig.assign(rig.voice_control, _switch("cc"))
    rig.assign(rig.general_control, _switch(
        "momentary-sysex", output=SwitchOutput("note", 3, 70)))
    consumes = rig.midi._feedback.consumes
    assert consumes("controller-a", [0xB0, 20, 64])
    assert consumes("controller-a", [0xF0, 0x01, 0xF7])
    assert not consumes("controller-a", [0xF0, 0x02, 0xF7])
    assert consumes("controller-a", [0x92, 70, 127])


def test_plain_assignments_are_not_consumed(rig):
    rig.assign(rig.voice_control, MidiControlAssignment(1, 60, ["controller-a"]))
    assert not rig.midi._feedback.consumes("controller-a", [0x90, 60, 100])


def test_momentary_piston_on_a_keyboard_never_sounds_or_reaches_the_host(rig):
    rig.organ.assign_keyboard(
        rig.organ.state.keyboards[0].object_id, "controller-a", 1)
    rig.assign(rig.voice_control, _switch("momentary-note", number=36))
    rig.connect()  # assigned devices are registered
    notes = []
    rig.midi.driver.add_virtual_note_listener(lambda *event: notes.append(event))
    rig.fire([0x90, 36, 100])
    rig.fire([0x80, 36, 0])
    assert rig.voice.enabled
    assert notes == []
    assert not any(m[1] == 36 and m[0] & 0x0F < 11 for m in rig.host_sent())
    rig.fire([0x90, 37, 100])  # an ordinary key still plays
    assert [event[1] for event in notes] == [37]


def test_tremolo_keeps_sending_its_host_note_after_a_type_change(rig):
    control_id = midi_control_id("tremolo", rig.organ.state.keyboards[0].object_id)
    rig.assign(control_id, _switch("momentary-program", 4, 30, number=5))
    rig.connect()
    device = rig.devices["a"].output_endpoint._port
    before = list(device.sent)
    rig.organ.set_tremolo_enabled(rig.organ.state.keyboards[0].object_id, True)
    _settle(rig.app)
    assert [0x93, 30, 127] in rig.host_sent()
    assert device.sent == before


def test_typed_assignment_without_host_note_survives_state_feedback(rig):
    control_id = midi_control_id("tremolo", rig.organ.state.keyboards[0].object_id)
    rig.assign(control_id, _switch("momentary-program", number=5))
    rig.assign(rig.voice_control, _switch("cc"))
    rig.send([0xC0, 5])
    rig.send([0xB0, 20, 127])
    rig.midi.panic_registers()
    assert not rig.voice.enabled


def test_poll_does_not_wait_for_the_lock_a_rescan_holds(rig):
    rig.assign(rig.voice_control, _switch("cc"))
    held, release = threading.Event(), threading.Event()

    def hold():
        with rig.midi._lock:
            held.set()
            release.wait(2)

    holder = threading.Thread(target=hold)
    holder.start()
    try:
        assert held.wait(1)
        started = time.monotonic()
        rig.midi.poll_messages()
        rig.midi.refresh_engine_routes()
        assert time.monotonic() - started < 0.5
        assert rig.midi._feedback.consumes("controller-a", [0xB0, 20, 127])
    finally:
        release.set()
        holder.join()


def test_note_input_with_output_override_keeps_the_pass_through(rig):
    consumes = rig.midi._feedback.consumes
    rig.assign(rig.general_control, MidiControlAssignment(
        1, 40, ["controller-a"], output=SwitchOutput("note", 3, 70)))
    assert not consumes("controller-a", [0x90, 40, 100])
    assert not consumes("controller-a", [0x80, 40, 0])
    assert consumes("controller-a", [0x92, 70, 127])  # the override's echo

    rig.assign(rig.general_control, MidiControlAssignment(
        1, 40, ["controller-a"], output=SwitchOutput("note", 1, 40)))
    assert not consumes("controller-a", [0x90, 40, 100])


def test_output_override_does_not_take_another_assignments_note(rig):
    rig.assign(rig.voice_control, MidiControlAssignment(1, 60, ["controller-a"]))
    rig.assign(rig.general_control, _switch(
        "momentary-program", number=5, output=SwitchOutput("note", 1, 60)))
    consumes = rig.midi._feedback.consumes
    assert not consumes("controller-a", [0x90, 60, 100])
    assert consumes("controller-a", [0xC0, 5])


def test_note_with_output_override_reaches_the_virtual_output(rig):
    rig.organ.assign_keyboard(
        rig.organ.state.keyboards[0].object_id, "controller-a", 1)
    rig.assign(rig.general_control, MidiControlAssignment(
        1, 40, ["controller-a"], output=SwitchOutput("note", 1, 40)))
    rig.connect()
    notes = []
    rig.midi.driver.add_virtual_note_listener(lambda *event: notes.append(event))
    rig.fire([0x90, 40, 100])
    assert [event[1] for event in notes] == [40]


# -- MIDI OUT of the new types -------------------------------------------------


def _port(rig, name="a"):
    return rig.devices[name].output_endpoint._port


def test_echo_of_typed_feedback_is_absorbed_and_not_forwarded(rig):
    rig.assign(rig.voice_control, _switch("momentary-cc"))
    rig.connect()
    rig.fire([0xB0, 20, 127])
    rig.fire([0x90, 1, 0])  # any later poll: the apply has arrived
    assert rig.voice.enabled
    assert _port(rig).sent[-1] == [0xB0, 20, 127]
    emitted = len(rig.emitted)
    rig.clock.now += 0.1
    rig.fire([0xB0, 20, 127])  # the echo
    assert len(rig.emitted) == emitted and rig.voice.enabled
    assert not any(m[1] == 20 and m[0] & 0xF0 == 0xB0 for m in rig.host_sent())
    rig.clock.now += 0.3
    rig.fire([0xB0, 20, 127])  # a real press
    assert len(rig.emitted) == emitted + 1 and not rig.voice.enabled


def test_tab_press_is_not_answered_and_its_echo_does_not_loop(rig):
    rig.assign(rig.voice_control, _switch("toggle-program", number=5))
    rig.connect()
    rig.send([0xC0, 5])
    for _ in range(3):
        rig.midi.poll_messages()
        _settle(rig.app)
    assert rig.voice.enabled
    assert _port(rig).sent == []
    rig.organ.set_voice_enabled(rig.voice.voice_id, False)
    _settle(rig.app)
    rig.midi.poll_messages()
    assert _port(rig).sent == [[0xC0, 5]]
    rig.clock.now += 0.1
    rig.fire([0xC0, 5])  # the console echoes its tab
    assert not rig.voice.enabled
    assert _port(rig).sent == [[0xC0, 5]]


def test_tab_is_not_flipped_back_between_press_and_apply(rig):
    rig.assign(rig.voice_control, _switch("toggle-program", number=5))
    rig.connect()
    rig.devices["a"].input_endpoint._port.fire([0xC0, 5])
    deadline = time.monotonic() + 1
    while rig.devices["a"]._messages.empty() and time.monotonic() < deadline:
        time.sleep(0.005)
    rig.midi.poll_messages()  # dispatches and syncs before any queued apply
    assert not rig.voice.enabled
    assert _port(rig).sent == []
    _settle(rig.app)
    rig.midi.poll_messages()
    assert rig.voice.enabled
    assert _port(rig).sent == []


def test_echo_read_late_by_the_ui_is_still_absorbed(rig):
    rig.assign(rig.voice_control, _switch("toggle-program", number=5))
    rig.connect()
    rig.organ.set_voice_enabled(rig.voice.voice_id, True)
    _settle(rig.app)
    rig.midi.poll_messages()
    assert _port(rig).sent == [[0xC0, 5]]
    rig.devices["a"].input_endpoint._port.fire([0xC0, 5])
    _settle(rig.app)  # the input thread saw it in time ...
    rig.clock.now += 0.6  # ... but the UI was busy
    rig.midi.poll_messages()
    _settle(rig.app)
    assert rig.emitted == [] and rig.voice.enabled


def test_echo_equal_to_a_passing_note_input_does_not_reach_the_host(rig):
    rig.organ.assign_keyboard(
        rig.organ.state.keyboards[0].object_id, "controller-a", 1)
    rig.assign(rig.voice_control, MidiControlAssignment(
        1, 40, ["controller-a"], output=SwitchOutput("note", 1, 40)))
    rig.connect()
    notes = []
    rig.midi.driver.add_virtual_note_listener(lambda *event: notes.append(event))
    rig.organ.set_voice_enabled(rig.voice.voice_id, True)
    _settle(rig.app)
    rig.midi.poll_messages()
    assert _port(rig).sent[-1] == [0x90, 40, 127]
    rig.clock.now += 0.1
    rig.fire([0x90, 40, 127])
    assert notes == [] and rig.voice.enabled


def test_combination_pulse_and_set_mode_reach_the_device(rig):
    button = midi_control_id("combination", "next")
    mode = midi_control_id("combination", "set")
    rig.assign(button, _switch("cc"))
    rig.assign(mode, _switch("cc", number=21))
    rig.connect()
    rig.midi.pulse_control_output(button)
    rig.midi.request_control_state(mode, True)
    assert _port(rig).sent == [
        [0xB0, 20, 127], [0xB0, 20, 0], [0xB0, 21, 127]]


@pytest.mark.parametrize("load", ["reload", "import"])
def test_loading_a_profile_assumes_the_tabs_off(rig, tmp_path, load):
    rig.assign(rig.voice_control, _switch("toggle-program", number=5))
    rig.connect()
    rig.organ.set_voice_enabled(rig.voice.voice_id, True)
    _settle(rig.app)
    rig.midi.poll_messages()
    assert _port(rig).sent == [[0xC0, 5]]
    if load == "reload":
        rig.midi.reload_profile_devices()
    else:
        path = tmp_path / "exported.json"
        rig.organ.export_configuration(path)
        rig.midi.import_configuration(str(path))
    rig.midi._pool.waitForDone(2000)
    _settle(rig.app)
    sent = []
    rig.midi._switch_output._send = (
        lambda device, message: sent.append(message) or True)
    rig.midi.poll_messages()
    voice = rig.organ.state.voices[rig.voice.voice_id]
    assert sent == ([[0xC0, 5]] if voice.is_enabled else [])
    assert rig.midi._switch_output._tabs.get(
        ("controller-a", 1, 5), False) is voice.is_enabled
    if load == "reload":
        assert voice.is_enabled


def test_panic_turns_a_typed_lamp_off(rig):
    rig.assign(rig.voice_control, _switch("cc"))
    rig.connect()
    rig.organ.set_voice_enabled(rig.voice.voice_id, True)
    _settle(rig.app)
    rig.midi.poll_messages()
    rig.midi.panic_registers()
    assert _port(rig).sent[-1] == [0xB0, 20, 0]


# -- a late host mirror -------------------------------------------------------


def test_late_host_mirror_does_not_make_two_typed_generals_oscillate(tmp_path):
    setup = _controller_setup(tmp_path, harness=False)
    window = setup.window
    window._control_panels = MainWindow._control_panels
    window._refresh = lambda *panels: None
    window._sync_cancelers = lambda: None

    class Receiver(QObject):
        @Slot(str, object, bool, object)
        def receive(self, *args):
            _dispatch_assignment(window, *args)

    receiver = Receiver()  # queued to the UI thread, as in the app
    setup.midi.assignment_message_received.connect(receiver.receive)
    second = setup.organ.create_general("Two")
    for note, general in ((5, setup.general), (6, second)):
        setup.organ.set_midi_assignment(
            midi_control_id("general", general.general_id),
            _switch("momentary-note", 2, 56 + note, input_channel=1,
                    number=note, host_confirms=True))
    setup.midi.refresh_engine_routes()
    setup.connect()
    driver = setup.midi.driver
    enqueue = driver._enqueue_input
    timers = []

    def delayed(item):
        if item[0] != "input_port":  # only the host's mirror is late
            return enqueue(item)
        timer = threading.Timer(0.06, enqueue, (item,))
        timers.append(timer)
        timer.start()

    driver._enqueue_input = delayed
    host = setup.rtmidi.outputs_opened_on(HOST_OUT)[0].sent
    port = setup.devices["a"].input_endpoint._port

    def run(seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            setup.midi.poll_messages()
            setup.app.processEvents()
            time.sleep(0.002)

    try:
        before = len(host)
        port.fire([0x90, 5, 100])
        run(0.03)
        port.fire([0x90, 6, 100])
        run(0.5)
        settled = len(host)
        run(0.3)
        assert len(host) == settled, "the generals keep switching each other"
        assert settled - before <= 4
        assert setup.organ.active_general_id == second.general_id
    finally:
        driver._enqueue_input = enqueue
        for timer in timers:
            timer.cancel()
        setup.midi.shutdown()


# -- a tab pressed during Detect ----------------------------------------------


def _scan_press(rig, message, cancel=False):
    """Detect on controller a, whose tab the user presses."""
    def ports():
        return rig.rtmidi.inputs_opened_on("Controller A")

    opened = len(ports())
    assert rig.midi.scan_for_control_assignment(rig.voice_control)
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline and (
        len(ports()) == opened or ports()[-1].callback is None
    ):
        time.sleep(0.002)
    ports()[-1].fire(list(message))  # the scan hears it ...
    rig.devices["a"].input_endpoint._port.fire(list(message))  # ... and so
    # does the registered device, whose queue the next poll reads
    time.sleep(0.1)  # the scanner hears it; the UI has not run yet
    if cancel:
        rig.midi.cancel_automatic_scan()
    rig.midi._pool.waitForDone(2000)
    _settle(rig.app)
    rig.midi.poll_messages()
    _settle(rig.app)


def _programs(rig):
    return [message for message in _port(rig).sent if message[0] == 0xC0]


def _poll(rig):
    rig.midi.poll_messages()
    _settle(rig.app)


def test_tab_pressed_while_detecting_a_new_assignment_is_turned_back(rig):
    rig.assign(rig.general_control, _switch("cc"))  # keeps a connected
    rig.connect()
    _scan_press(rig, [0xC0, 5])
    rig.assign(rig.voice_control, _switch("toggle-program", number=5))
    _poll(rig)
    _poll(rig)
    assert _programs(rig) == [[0xC0, 5]]
    assert not rig.voice.enabled


@pytest.mark.parametrize("cancel", [False, True])
def test_detect_press_on_an_existing_toggling_tab_counts_once(rig, cancel):
    rig.assign(rig.voice_control, _switch("toggle-program", number=5))
    rig.connect()
    _scan_press(rig, [0xC0, 5], cancel=cancel)
    _poll(rig)
    assert rig.emitted == [] and not rig.voice.enabled
    assert _programs(rig) == [[0xC0, 5]]


def test_detected_press_is_ignored_by_a_momentary_assignment(rig):
    rig.assign(rig.general_control, _switch("cc"))
    rig.connect()
    _scan_press(rig, [0xC0, 5])
    rig.assign(rig.voice_control, _switch("momentary-program", number=5))
    _poll(rig)
    assert _programs(rig) == []
