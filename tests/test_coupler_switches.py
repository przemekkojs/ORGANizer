"""Couplers (C) and Octaves (O) switches: silence couplers, keep their state."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

from midi.messages import ControlKey  # noqa: E402
from organizer.models import midi_control_id  # noqa: E402
from organizer.services.midi_components.engine_adapter import EngineAdapter  # noqa: E402
from organizer.services.midi_service import MidiService  # noqa: E402
from organizer.services.organ_service import OrganService  # noqa: E402
from tests.fakes import FakeEngine, FakeRtMidi, qt_app  # noqa: E402

# name: (sounding keyboard, played keyboard, shift, mode)
_COUPLERS = {
    "I/I": ("I", "I", 0, "all"),
    "II/I": ("II", "I", 0, "all"),
    "II/I B": ("II", "I", 0, "bass"),
    "II/I-Super": ("II", "I", 12, "all"),
    "I-Sub": ("I", "I", -12, "all"),
    "I/II": ("I", "II", 0, "all"),
}


def _find(organ, name):
    source, destination, shift, mode = _COUPLERS[name]
    ids = {k.name: k.object_id for k in organ.state.keyboards}
    return next(
        c for c in organ.state.couplers
        if (c.source_id, c.destination_id, c.octave_shift, c.mode)
        == (ids[source], ids[destination], shift, mode))


def _organ(tmp_path):
    qt_app()
    organ = OrganService(tmp_path / "organizer.json")
    organ.add_keyboard("I", "Manual", "one")
    organ.add_keyboard("II", "Manual", "two")
    for name in _COUPLERS:
        _find(organ, name).enabled = True
    return organ


def _setup(tmp_path):
    organ = _organ(tmp_path)
    engine = FakeEngine()
    engine.adapter = EngineAdapter(engine, organ)
    return organ, engine


def _id(organ, keyboard):
    return next(k.object_id for k in organ.state.keyboards if k.name == keyboard)


def _key(coupler):
    return ControlKey("note", coupler.midi_channel, coupler.midi_note)


def _silenced(organ):
    return {name for name in _COUPLERS if _find(organ, name).cancelled}


@pytest.mark.parametrize("kind,scope,expected", [
    ("couplers", "general", {"II/I", "II/I B", "I/II"}),
    ("couplers", "I", {"II/I", "II/I B"}),
    ("octaves", "general", {"II/I-Super", "I-Sub"}),
    ("octaves", "I", {"II/I-Super", "I-Sub"}),
    ("couplers", "II", {"I/II"}),
])
def test_switch_silences_only_its_couplers(tmp_path, kind, scope, expected):
    organ = _organ(tmp_path)
    scope = scope if scope == "general" else _id(organ, scope)
    assert organ.set_group(kind, scope, False) is True
    assert _silenced(organ) == expected
    for name in _COUPLERS:
        coupler = _find(organ, name)
        assert coupler.is_enabled
        assert coupler.sounds is (name not in expected)


def test_switch_sends_host_off_then_on_unconfirmed(tmp_path):
    organ, engine = _setup(tmp_path)
    sub = _find(organ, "I-Sub")
    for name in _COUPLERS:
        _find(organ, name).enabled = name == "I-Sub"
    organ.set_group("octaves", "general", False)
    assert engine.unconfirmed == [(_key(sub), 0, {"host"})]
    organ.set_group("octaves", "general", True)
    assert engine.unconfirmed[-1] == (_key(sub), 1, {"host"})
    assert engine.requests == []


def test_both_scopes_must_allow(tmp_path):
    organ = _organ(tmp_path)
    organ.set_group("couplers", "general", False)
    organ.set_group("couplers", _id(organ, "I"), False)
    organ.set_group("couplers", "general", True)
    assert _silenced(organ) == {"II/I", "II/I B"}


def test_hand_toggle_while_off_is_model_only(tmp_path):
    organ, engine = _setup(tmp_path)
    organ.set_group("couplers", "general", False)
    sent = len(engine.unconfirmed)
    coupler = _find(organ, "II/I")
    for enabled in (False, True):
        organ.set_coupler(*coupler.route, enabled)
        assert coupler.enabled is enabled
    assert engine.requests == []
    assert len(engine.unconfirmed) == sent


def test_recall_and_general_send_no_on_while_off(tmp_path):
    organ, engine = _setup(tmp_path)
    organ.save_combination(1)
    general = organ.create_general("G")
    organ.set_general_coupler_state(general.general_id, _find(organ, "II/I").key, True)
    organ.set_group("couplers", "general", False)
    coupler = _find(organ, "II/I")
    organ.set_coupler(*coupler.route, False)
    stored = organ.combination_states(1)
    organ.set_combination_states(stored.voice_states, stored.coupler_states)
    organ.set_general_active(general.general_id, True)
    assert coupler.is_enabled
    assert [r for r in engine.requests if r[0] == _key(coupler) and r[1]] == []
    assert [u for u in engine.unconfirmed if u[0] == _key(coupler) and u[1]] == []


def test_saving_combination_while_off_keeps_coupler_on(tmp_path):
    organ = _organ(tmp_path)
    organ.set_group("couplers", "general", False)
    organ.save_combination(2)
    assert organ.combination_states(2).coupler_states[_find(organ, "II/I").key] is True


def test_external_host_on_while_off_is_answered_off(tmp_path):
    organ, engine = _setup(tmp_path)
    organ.set_group("couplers", "general", False)
    coupler = _find(organ, "II/I")
    sent = len(engine.unconfirmed)
    organ.apply_midi_change(midi_control_id("coupler", *coupler.key), 1)
    assert coupler.enabled is True
    assert engine.unconfirmed[sent:] == [(_key(coupler), 0, {"host"})]


def test_keyboard_added_while_off_has_silent_couplers(tmp_path):
    organ = _organ(tmp_path)
    organ.set_group("couplers", "general", False)
    added = organ.add_keyboard("III", "Manual", "three")
    plain = [c for c in organ.state.couplers
             if added.object_id in (c.source_id, c.destination_id)
             and c.source_id != c.destination_id and c.octave_shift == 0]
    assert plain and all(c.cancelled for c in plain)


def test_switches_are_not_saved_and_reset_on_load(tmp_path):
    organ = _organ(tmp_path)
    for kind in ("couplers", "octaves"):
        organ.set_group(kind, "general", False)
        organ.set_group(kind, _id(organ, "I"), False)
    data = str(organ.state.to_dict())
    assert "couplers_on" not in data and "octaves_on" not in data
    organ.flush()
    again = OrganService(tmp_path / "organizer.json")
    assert again.group_state("couplers", "general") is True
    assert not any(c.cancelled for c in again.state.couplers)


def test_crescendo_config_load_keeps_switches(tmp_path):
    organ = _organ(tmp_path)
    organ.create_empty_profile("P")
    organ.add_keyboard("I", "Manual", "one")
    organ.add_keyboard("II", "Manual", "two")
    organ.add_crescendo_stage()
    config_id = organ.create_crescendo_config("c")
    organ.set_group("couplers", "general", False)
    organ.set_group("octaves", _id(organ, "I"), False)
    organ.load_crescendo_config(config_id)
    assert organ.group_state("couplers", "general") is False
    assert organ.group_state("octaves", _id(organ, "I")) is False
    assert _find(organ, "II/I").cancelled


def test_midi_ids_listed_and_assignable(tmp_path):
    organ = _organ(tmp_path)
    for scope in ("general", _id(organ, "I")):
        for kind in ("couplers", "octaves"):
            control_id = midi_control_id("canceler", kind, scope)
            assert organ.has_midi_control(control_id)
            assert organ.midi_control_states()[control_id] is True
    organ.set_midi_control_state(
        midi_control_id("canceler", "octaves", "general"), False)
    assert organ.group_state("octaves", "general") is False


def test_routing_drops_and_restores_cancelled_couplers(tmp_path):
    organ = _organ(tmp_path)
    rtmidi = FakeRtMidi(["one", "two", "ORGANizer-Input", "ORGANizer-Output"])
    midi = MidiService(organ, rtmidi_module=rtmidi)
    routes = []
    original = midi.driver.set_keyboard_couplers
    midi.driver.set_keyboard_couplers = lambda r: (routes.append(set(r)), original(r))
    ids = {k.name: k for k in organ.state.keyboards}
    try:
        for keyboard in ids.values():
            midi.driver.register_device(_device(rtmidi, keyboard.device_id))
        coupled = (ids["II"].channel, ids["I"].channel, 0)
        midi.sync_couplers_and_wait()
        assert coupled in routes[-1]
        organ.set_group("couplers", "general", False)
        midi.sync_couplers_and_wait()
        assert coupled not in routes[-1]
        organ.set_group("couplers", "general", True)
        midi.sync_couplers_and_wait()
        assert coupled in routes[-1]
    finally:
        midi.shutdown()


def _device(rtmidi, name):
    from midi import MidiDevice

    return MidiDevice(name, name, rtmidi_module=rtmidi)


def test_device_press_on_cancelled_coupler_edits_hand_state_only(tmp_path):
    from PySide6.QtCore import QCoreApplication

    organ, engine = _setup(tmp_path)
    coupler = _find(organ, "II/I")
    coupler.enabled = False
    organ.set_group("couplers", "general", False)
    sent = len(engine.unconfirmed)  # the switch itself sends the host Offs
    assert engine.press_interceptor(_key(coupler), 1, "pad") is True
    QCoreApplication.processEvents()
    assert coupler.enabled is True
    assert (_key(coupler), 1, {"pad"}) in engine.unconfirmed
    assert all(item[2] != {"host"} for item in engine.unconfirmed[sent:])
    assert engine.requests == []


@pytest.mark.parametrize("replace", ["load", "import"])
def test_replacing_the_instrument_turns_silenced_couplers_back_on(tmp_path, replace):
    organ, engine = _setup(tmp_path)
    organ.create_empty_profile("A")
    organ.add_keyboard("I", "Manual", "one")
    organ.add_keyboard("II", "Manual", "two")
    coupler = _find(organ, "II/I")
    organ.set_coupler(*coupler.route, True)
    coupler.enabled = True
    second = organ.create_profile("B")
    exported = tmp_path / "exported.json"
    organ.export_configuration(exported)
    organ.set_group("couplers", "general", False)
    sent = len(engine.unconfirmed)
    if replace == "load":
        organ.load_profile(second)
    else:
        organ.import_configuration(exported)
    assert _find(organ, "II/I").sounds
    assert (_key(_find(organ, "II/I")), 1, {"host"}) in engine.unconfirmed[sent:]


@pytest.mark.parametrize("kind,name,shift", [
    ("couplers", "II/I", 0), ("octaves", "I-Sub", -12)])
def test_switching_releases_and_restores_held_keys(tmp_path, kind, name, shift):
    organ = _organ(tmp_path)
    for other in _COUPLERS:
        _find(organ, other).enabled = other in (name, "I/I")
    rtmidi = FakeRtMidi(["one", "two", "ORGANizer-Input", "ORGANizer-Output"])
    midi = MidiService(organ, rtmidi_module=rtmidi)
    ids = {k.name: k for k in organ.state.keyboards}
    played = ids["I"]
    sounding_on = ids[_COUPLERS[name][0]].channel
    coupled = (sounding_on, 60 + shift)
    events = []
    midi.driver.add_virtual_note_listener(
        lambda channel, note, on: events.append((channel, note, on)))

    def sounding():
        held = set()
        for channel, note, on in events:
            (held.add if on else held.discard)((channel, note))
        return held

    try:
        for keyboard in ids.values():
            midi.driver.register_device(
                _device(rtmidi, keyboard.device_id), channel=keyboard.channel)
        midi.sync_couplers_and_wait()
        midi.driver.process_device_message(played.device_id, [0x90, 60, 100])
        assert sounding() == {(played.channel, 60), coupled}
        organ.set_group(kind, "general", False)
        midi.sync_couplers_and_wait()
        assert sounding() == {(played.channel, 60)}
        organ.set_group(kind, "general", True)
        midi.sync_couplers_and_wait()
        assert sounding() == {(played.channel, 60), coupled}
        midi.driver.process_device_message(played.device_id, [0x80, 60, 0])
        assert sounding() == set()
    finally:
        midi.shutdown()


def test_flushing_suppressed_couplers_sends_nothing_for_silenced_ones(tmp_path):
    organ, engine = _setup(tmp_path)
    coupler = _find(organ, "II/I")
    coupler.enabled = False
    organ.suppress("couplers")
    organ.set_coupler_silently(*coupler.route, True)
    organ.set_group("couplers", "general", False)
    assert organ.flush_suppressed("couplers") == []
    assert engine.requests == []
