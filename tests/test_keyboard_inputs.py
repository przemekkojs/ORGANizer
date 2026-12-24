"""Keyboard inputs: model, channels and the zones the driver gets."""
import pytest

from midi.device import MidiDeviceInfo
from midi.zones import InputZone
from organizer.models import KeyboardInput, OrganState
from organizer.services.midi_service import MidiService
from organizer.services.organ_service import OrganService
from tests.fakes import FakeRtMidi, qt_app


def _organ(tmp_path):
    return OrganService(tmp_path / "organizer.json")


@pytest.fixture
def rig(tmp_path):
    qt_app()
    organ = _organ(tmp_path)
    midi = MidiService(organ, rtmidi_module=FakeRtMidi(["Keys", "Pads"]))
    for name in ("Keys", "Pads"):
        midi._infos[name] = MidiDeviceInfo(
            device_id=name, name=name, input_name=name, output_name=None,
            input_port=None, output_port=None)
    yield organ, midi
    midi.shutdown()


def play(midi, device_id, *messages):
    heard = []
    remove = midi.driver.add_virtual_note_listener(
        lambda channel, note, on: heard.append((channel, note, on)))
    device = next(d for d in midi.driver.devices if d.device_id == device_id)
    for message in messages:
        midi.driver.process_device_message(device, message)
    remove()
    return heard


def sync(midi):
    midi._register_assigned_devices()


def test_round_trip(tmp_path):
    organ = _organ(tmp_path)
    keyboard = organ.add_keyboard("Great", "Manual", "Keys")
    inputs = [KeyboardInput("Keys", 2, 36, 59, -12), KeyboardInput("Pads")]
    organ.set_keyboard_inputs(keyboard.object_id, inputs)
    loaded = OrganState.from_dict(organ.state.to_dict()).keyboards[0]
    assert loaded.inputs == inputs
    assert loaded.device_id == "Keys"


def test_default_is_not_saved(tmp_path):
    organ = _organ(tmp_path)
    keyboard = organ.add_keyboard("Great", "Manual", "Keys")
    organ.set_keyboard_inputs(keyboard.object_id, [KeyboardInput("Pads")])
    assert keyboard.inputs == [] and keyboard.device_id == "Pads"
    assert "inputs" not in organ.state.to_dict()["keyboards"][0]


@pytest.mark.parametrize("inputs", [
    [], [KeyboardInput("Keys", low=60, high=59)], [KeyboardInput("")],
    [KeyboardInput("Keys", channel=17)], [KeyboardInput("Keys", transpose=200)],
    [KeyboardInput("Box")],
])
def test_invalid_inputs_are_refused(tmp_path, inputs):
    organ = _organ(tmp_path)
    keyboard = organ.add_keyboard("Great", "Manual", "Keys")
    organ.add_controller("Combinations", "Comb", "Box")
    with pytest.raises(ValueError):
        organ.set_keyboard_inputs(keyboard.object_id, inputs)
    assert keyboard.inputs == [] and keyboard.device_id == "Keys"


def test_combinations_cannot_take_an_extra_input_device(tmp_path):
    organ = _organ(tmp_path)
    keyboard = organ.add_keyboard("Great", "Manual", "Keys")
    organ.set_keyboard_inputs(
        keyboard.object_id, [KeyboardInput("Keys"), KeyboardInput("Box")])
    with pytest.raises(ValueError):
        organ.add_controller("Combinations", "Comb", "Box")


def test_legacy_shared_device_keeps_one_channel(tmp_path):
    organ = _organ(tmp_path)
    a = organ.add_keyboard("A", "Manual", "Keys")
    b = organ.add_keyboard("B", "Manual", "Keys")
    assert a.channel == b.channel == 1


def test_split_keyboards_get_distinct_channels_and_share_again(tmp_path):
    organ = _organ(tmp_path)
    a = organ.add_keyboard("A", "Manual", "Keys")
    b = organ.add_keyboard("B", "Manual", "Keys")
    organ.set_keyboard_inputs(a.object_id, [KeyboardInput("Keys", low=60)])
    assert (a.channel, b.channel) == (1, 2)
    c = organ.add_keyboard("C", "Manual", "Keys")
    assert c.channel == 3
    organ.set_keyboard_inputs(a.object_id, [KeyboardInput("Keys")])
    assert (a.channel, b.channel, c.channel) == (1, 1, 1)


def test_removing_the_split_keyboard_shares_the_channel_again(tmp_path):
    organ = _organ(tmp_path)
    a = organ.add_keyboard("A", "Manual", "Keys")
    b = organ.add_keyboard("B", "Manual", "Keys")
    c = organ.add_keyboard("C", "Manual", "Keys")
    organ.set_keyboard_inputs(c.object_id, [KeyboardInput("Keys", low=60)])
    organ.remove_keyboard(c.object_id)
    assert a.channel == b.channel


def test_leaving_a_shared_device_takes_a_free_channel(tmp_path):
    organ = _organ(tmp_path)
    a = organ.add_keyboard("A", "Manual", "Keys")
    b = organ.add_keyboard("B", "Manual", "Keys")
    organ.set_keyboard_inputs(a.object_id, [KeyboardInput("Pads")])
    assert a.channel != b.channel


def test_assigning_a_device_keeps_the_ranges(tmp_path):
    organ = _organ(tmp_path)
    a = organ.add_keyboard("A", "Manual", "Keys")
    organ.set_keyboard_inputs(a.object_id, [KeyboardInput("Keys", low=60)])
    organ.assign_keyboard(a.object_id, "Pads", a.channel)
    assert a.inputs == [KeyboardInput("Pads", low=60)]


def test_zones_built_from_keyboards(rig):
    organ, midi = rig
    bass = organ.add_keyboard("Bass", "Pedal", "Keys")
    great = organ.add_keyboard("Great", "Manual", "Keys")
    organ.set_keyboard_inputs(bass.object_id, [KeyboardInput("Keys", high=59)])
    organ.set_keyboard_inputs(
        great.object_id,
        [KeyboardInput("Keys", low=60), KeyboardInput("Pads", transpose=12)])
    sync(midi)
    assert midi.driver._input_zones == {
        "Keys": [InputZone("Keys", None, 0, 59, 0, bass.channel),
                 InputZone("Keys", None, 60, 127, 0, great.channel)],
        "Pads": [InputZone("Pads", None, 0, 127, 12, great.channel)],
    }
    assert play(midi, "Keys", [0x90, 40, 1], [0x90, 70, 1]) == [
        (bass.channel, 40, True), (great.channel, 70, True)]
    assert play(midi, "Pads", [0x90, 50, 1]) == [(great.channel, 62, True)]


def test_plain_keyboards_have_no_zones(rig):
    organ, midi = rig
    organ.add_keyboard("A", "Manual", "Keys")
    organ.add_keyboard("B", "Manual", "Keys")
    sync(midi)
    assert midi.driver._input_zones == {}
    assert play(midi, "Keys", [0x93, 60, 1]) == [(1, 60, True)]


def test_coupler_between_split_keyboards(rig):
    organ, midi = rig
    bass = organ.add_keyboard("Bass", "Pedal", "Keys")
    great = organ.add_keyboard("Great", "Manual", "Keys")
    organ.set_keyboard_inputs(bass.object_id, [KeyboardInput("Keys", high=59)])
    organ.set_keyboard_inputs(great.object_id, [KeyboardInput("Keys", low=60)])
    organ.set_coupler(great.object_id, bass.object_id, 0, True)
    qt_app().processEvents()
    sync(midi)
    assert sorted(play(midi, "Keys", [0x90, 40, 1])) == sorted(
        [(bass.channel, 40, True), (great.channel, 40, True)])


def test_missing_device_keeps_inputs(rig):
    organ, midi = rig
    great = organ.add_keyboard("Great", "Manual", "Keys")
    inputs = [KeyboardInput("Keys"), KeyboardInput("Gone", channel=3)]
    organ.set_keyboard_inputs(great.object_id, inputs)
    sync(midi)
    assert great.inputs == inputs
    assert {d.device_id for d in midi.driver.devices} == {"Keys"}


def test_extra_input_device_is_not_abandoned(rig):
    organ, midi = rig
    a = organ.add_keyboard("A", "Manual", "Keys")
    b = organ.add_keyboard("B", "Manual", "Pads")
    organ.set_keyboard_inputs(
        a.object_id, [KeyboardInput("Keys"), KeyboardInput("Pads")])
    assert midi.abandoned_device(b.object_id, "Keys") is None


def test_suggested_channel_on_a_split_device_is_free(rig):
    organ, midi = rig
    a = organ.add_keyboard("A", "Manual", "Keys")
    b = organ.add_keyboard("B", "Manual", "Pads")
    organ.set_keyboard_inputs(a.object_id, [KeyboardInput("Keys", low=60)])
    sync(midi)
    channel = midi.suggested_channel("Keys", b.object_id)
    assert channel != a.channel
    organ.assign_keyboard(b.object_id, "Keys", channel)
    assert b.channel == channel


def test_a_keyboard_channel_taken_from_a_controller_moves_the_controller(rig):
    organ, midi = rig
    errors = []
    midi.error_occurred.connect(errors.append)
    midi._infos["Box"] = MidiDeviceInfo(
        device_id="Box", name="Box", input_name="Box", output_name=None,
        input_port=None, output_port=None)
    organ.add_keyboard("A", "Manual", "Keys")
    b = organ.add_keyboard("B", "Manual", "Keys")
    organ.add_controller("Swell", "Sw", "Box", 11)
    sync(midi)
    assert midi.driver.assignments["Box"] == 2
    organ.set_keyboard_inputs(b.object_id, [KeyboardInput("Pads")])
    sync(midi)
    assert b.channel == 2 and errors == []
    assert midi.driver.assignments["Pads"] == 2
    assert midi.driver.assignments["Box"] != 2


def test_a_stale_reservation_does_not_block_a_moved_keyboard(rig):
    organ, midi = rig
    errors = []
    midi.error_occurred.connect(errors.append)
    organ.add_keyboard("A", "Manual", "Keys")
    b = organ.add_keyboard("B", "Manual", "Keys")
    # A device used earlier still has channel 2 written down.
    midi.driver._preferences["Old"] = {"channel": 2}
    organ.set_keyboard_inputs(b.object_id, [KeyboardInput("Pads")])
    sync(midi)
    assert errors == []
    assert midi.driver.assignments["Pads"] == b.channel == 2
    assert midi.driver.reserved_channels.get("Old") != 2
