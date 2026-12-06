"""Fonds/Anches state is pushed to assigned controllers at startup."""
from organizer.models import MidiControlAssignment, midi_control_id
from tests.test_midi_assignments import _controller_setup, _sent, _settle


def _startup(setup):
    setup.midi._startup_couplers_sent = False
    setup.midi._send_startup_couplers()
    _settle(setup.app)


def _assign(setup, kind, scope, note):
    setup.organ.set_midi_assignment(
        midi_control_id("canceler", kind, scope),
        MidiControlAssignment(5, note, ["controller-a"]),
    )


def test_startup_sends_group_state_to_assigned_device(tmp_path):
    setup = _controller_setup(tmp_path)
    try:
        kid = setup.organ.state.keyboards[0].object_id
        _assign(setup, "anches", kid, 41)
        _assign(setup, "fonds", kid, 42)
        setup.organ._cancelers.set_group("fonds", kid, False)
        setup.connect()
        _startup(setup)
        sent = [list(m) for m in _sent(setup, "a")]
        assert [0x94, 41, 100] in sent  # Anches ON (default)
        assert [0x84, 42, 0] in sent  # Fonds OFF
    finally:
        setup.midi.shutdown()


def test_startup_group_state_covers_general_scope(tmp_path):
    setup = _controller_setup(tmp_path)
    try:
        _assign(setup, "anches", "general", 43)
        setup.connect()
        _startup(setup)
        assert [0x94, 43, 100] in [list(m) for m in _sent(setup, "a")]
    finally:
        setup.midi.shutdown()


def test_startup_group_state_skips_unassigned(tmp_path):
    setup = _controller_setup(tmp_path)
    try:
        setup.connect()
        before = len(_sent(setup, "a"))
        _startup(setup)
        assert len(_sent(setup, "a")) == before
    finally:
        setup.midi.shutdown()


def test_startup_group_state_sent_once(tmp_path):
    setup = _controller_setup(tmp_path)
    try:
        kid = setup.organ.state.keyboards[0].object_id
        _assign(setup, "anches", kid, 41)
        setup.connect()
        _startup(setup)
        count = len(_sent(setup, "a"))
        setup.midi._send_startup_couplers()
        _settle(setup.app)
        assert len(_sent(setup, "a")) == count
    finally:
        setup.midi.shutdown()
