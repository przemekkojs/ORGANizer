from midi import MidiDevice
from organizer.services.midi_service import MidiService
from organizer.services.organ_service import OrganService
from tests.fakes import FakeRtMidi, wait_until


def test_organ_coupler_a_to_b_routes_b_input_to_both_channels(tmp_path):
    organ_service = OrganService(tmp_path / "organizer.json")
    keyboard_a = organ_service.add_keyboard("A", "Manual", "a")
    keyboard_b = organ_service.add_keyboard("B", "Manual", "b")
    for item in list(organ_service.state.couplers):  # unisons default ON
        organ_service.set_coupler(
            item.source_id, item.destination_id, item.octave_shift, False
        )
    organ_service.set_coupler(keyboard_a.object_id, keyboard_b.object_id, 0, True)

    rtmidi = FakeRtMidi(
        ["A", "B", "ORGANizer-Input", "ORGANizer-Output"],
        ["A", "B", "ORGANizer-Input", "ORGANizer-Output"],
    )
    midi_service = MidiService(organ_service, rtmidi_module=rtmidi)
    midi_service.driver.register_device(
        MidiDevice("A", "a", rtmidi_module=rtmidi), channel=1
    )
    midi_service.driver.register_device(
        MidiDevice("B", "b", rtmidi_module=rtmidi), channel=2
    )

    try:
        midi_service._apply_couplers(organ_service.state)
        midi_service.driver.start()
        midi_service.driver.process_device_message("b", [0x91, 60, 100])
        midi_service.driver.process_device_message("a", [0x90, 62, 100])

        output = midi_service.driver._virtual_output
        assert wait_until(lambda: len(output.sent) >= 2)
        assert output.sent == [
            [0x91, 60, 100],
            [0x90, 60, 100],
        ]
    finally:
        midi_service.shutdown()
