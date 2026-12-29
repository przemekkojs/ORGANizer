"""MIDI assignment of the Floating Division and accessory switches: like the
Tremolo, with no protocol key."""
import pytest

from organizer.models import MidiControlAssignment, midi_control_id
from organizer.models.aux_registers import accessory_key, couple_key
from organizer.ui.main_window import MainWindow
from tests.test_midi_assignments import (
    _controller_setup,
    _fire,
    _host_sent,
    _sent,
    _settle,
)

SWITCHES = {
    "accessory": lambda keyboard: accessory_key("glocken", keyboard.object_id),
    "coupler": lambda keyboard: couple_key(keyboard.object_id),
}


def _switch_on_device_a(tmp_path, kind="accessory", assignment=None):
    setup = _controller_setup(tmp_path)
    # A changed model-only control makes the window refresh its panels.
    setup.window._control_panels = MainWindow._control_panels
    setup.window._refresh = lambda *panels: None
    setup.keyboard = setup.organ.state.keyboards[0]
    setup.key = SWITCHES[kind](setup.keyboard)
    setup.control_id = midi_control_id("aux", setup.key)
    setup.organ.set_midi_assignment(
        setup.control_id,
        assignment or MidiControlAssignment(5, 40, ["controller-a"]))
    setup.connect()
    return setup


@pytest.fixture(params=sorted(SWITCHES))
def setup(tmp_path, request):
    setup = _switch_on_device_a(tmp_path, request.param)
    yield setup
    setup.midi.shutdown()


def test_a_toggle_sends_unconfirmed_feedback_to_host_and_device(setup):
    before = len(_host_sent(setup))
    assert setup.organ.set_aux_enabled(setup.key, True)
    _settle(setup.app)
    assert _host_sent(setup)[before:] == [[0x94, 40, 127]]
    assert _sent(setup, "a") == [[0x94, 40, 127]]
    assert _sent(setup, "b") == []
    setup.organ.set_aux_enabled(setup.key, False)
    _settle(setup.app)
    assert _host_sent(setup)[before:] == [[0x94, 40, 127], [0x84, 40, 0]]
    assert _sent(setup, "a") == [[0x94, 40, 127], [0x84, 40, 0]]


def test_a_device_note_toggles_it(setup):
    _fire(setup, "a", [0x94, 40, 100])
    assert setup.organ.aux_enabled(setup.key)
    assert setup.organ.midi_control_states()[setup.control_id] is True
    assert _sent(setup, "a") == [[0x94, 40, 127]]
    _fire(setup, "a", [0x84, 40, 0])
    assert not setup.organ.aux_enabled(setup.key)


def test_a_host_note_toggles_it_and_its_echo_is_absorbed(setup):
    setup.rtmidi.fire_port("ORGANizer-Input", [0x94, 40, 100])
    _settle(setup.app, 0.08)
    assert setup.organ.aux_enabled(setup.key)
    before = len(_host_sent(setup))
    setup.rtmidi.fire_port("ORGANizer-Input", [0x94, 40, 127])  # the mirror
    _settle(setup.app, 0.08)
    assert setup.organ.aux_enabled(setup.key) and len(_host_sent(setup)) == before
    setup.rtmidi.fire_port("ORGANizer-Input", [0x84, 40, 0])
    _settle(setup.app, 0.08)
    assert not setup.organ.aux_enabled(setup.key)


def test_a_general_driven_change_sends_feedback_once(setup):
    general = setup.organ.create_general("Tutti")
    setup.organ.set_general_aux_state(general.general_id, setup.key, True)
    _settle(setup.app)
    before = len(_host_sent(setup))
    setup.organ.trigger_general(general.general_id)
    setup.organ.flush_effective_changes(({}, {}, {}))  # the window's flush
    _settle(setup.app)
    assert setup.organ.aux_effective(setup.key)
    assert [m for m in _host_sent(setup)[before:] if m[1] == 40] == [[0x94, 40, 127]]
    assert _sent(setup, "a") == [[0x94, 40, 127]]


def test_startup_sends_an_assigned_state_and_panic_puts_it_out(setup):
    setup.organ.state.aux[setup.key].enabled = True  # loaded state
    setup.midi._startup_couplers_sent = False
    before = len(_host_sent(setup))
    setup.midi._send_startup_couplers()
    _settle(setup.app)
    assert [0x94, 40, 127] in _host_sent(setup)[before:]
    assert _sent(setup, "a") == [[0x94, 40, 127]]
    setup.midi.panic_registers()
    _settle(setup.app)
    assert not setup.organ.aux_effective(setup.key)
    assert [0x84, 40, 0] in _sent(setup, "a")  # among the Panic burst


def test_an_unassigned_switch_sends_nothing(tmp_path):
    setup = _controller_setup(tmp_path)
    try:
        setup.connect()
        keyboard = setup.organ.state.keyboards[0]
        _settle(setup.app)
        before = list(_host_sent(setup))
        for switch in SWITCHES.values():
            assert setup.organ.set_aux_enabled(switch(keyboard), True)
        setup.midi._startup_couplers_sent = False
        setup.midi._send_startup_couplers()
        _settle(setup.app)
        assert [m for m in _host_sent(setup)[len(before):] if m[1] == 40] == []
        assert all(_sent(setup, name) == [] for name in "abc")
    finally:
        setup.midi.shutdown()


def test_a_toggling_program_change_tab_follows_the_switch(tmp_path):
    setup = _switch_on_device_a(tmp_path, assignment=MidiControlAssignment(
        None, None, ["controller-a"], type="toggle-program", input_channel=3,
        number=7))
    try:
        _settle(setup.app)
        before = len(_sent(setup, "a"))
        setup.organ.set_aux_enabled(setup.key, True)
        setup.midi._switch_output.sync()
        _settle(setup.app)
        assert _sent(setup, "a")[before:] == [[0xC2, 7]]
    finally:
        setup.midi.shutdown()


def test_removing_the_keyboard_drops_the_assignment(tmp_path):
    setup = _switch_on_device_a(tmp_path)
    try:
        assert setup.control_id in setup.organ.midi_control_ids()
        setup.organ.remove_keyboard(setup.keyboard.object_id)
        setup.organ.save()
        assert setup.control_id not in setup.organ.state.midi_assignments
    finally:
        setup.midi.shutdown()
