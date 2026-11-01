import threading
import time

from PySide6.QtCore import QCoreApplication

from midi.device import MidiDeviceInfo
from organizer.services.midi_service import MidiService
from organizer.services.organ_service import OrganService
from tests.fakes import FakeRtMidi


def test_cc_scan_ignores_note_messages_and_returns_first_cc(tmp_path):
    rtmidi = FakeRtMidi(["Controller"])
    service = MidiService(
        OrganService(tmp_path / "organizer.json"), rtmidi_module=rtmidi
    )
    cancel_event = threading.Event()
    result = []
    worker = threading.Thread(
        target=lambda: result.append(
            service._wait_for_message(cancel_event, message_kind="cc")
        )
    )
    worker.start()
    try:
        deadline = time.monotonic() + 1
        while time.monotonic() < deadline:
            scan_inputs = [
                item
                for item in rtmidi.inputs
                if item.open and item.callback is not None
            ]
            if scan_inputs:
                break
            time.sleep(0.005)
        else:
            raise AssertionError("MIDI scan input did not open")

        scan_inputs[-1].fire([0x90, 60, 100])
        time.sleep(0.02)
        assert result == []

        scan_inputs[-1].fire([0xB2, 74, 91])
        worker.join(timeout=1)

        assert not worker.is_alive()
        assert result[0] is not None
        info, message = result[0]
        assert info.name == "Controller"
        assert message == [0xB2, 74, 91]
    finally:
        cancel_event.set()
        worker.join(timeout=1)
        service.shutdown()


def test_host_midi_updates_controller_and_ui_output_reaches_host(tmp_path):
    app = QCoreApplication.instance() or QCoreApplication([])
    organ_service = OrganService(tmp_path / "organizer.json")
    swell = organ_service.add_controller("Swell", "Swell", "device", 11)
    organ_service.set_device_infos(
        [
            MidiDeviceInfo(
                "device", "Device", "Device", "Device", 0, 0
            )
        ]
    )
    rtmidi = FakeRtMidi(["Device", "ORGANizer"])
    service = MidiService(organ_service, rtmidi_module=rtmidi)
    received = []
    service.message_received.connect(
        lambda device_id, message: received.extend(
            organ_service.update_from_midi(device_id, message)
        )
    )

    try:
        service.driver.start()
        rtmidi.inputs[0].fire([0xB0, 11, 80])
        deadline = time.monotonic() + 1
        while not received and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.005)

        assert received == [swell]
        assert swell.value == 80

        service._send_cc("device", 11, 45)

        assert rtmidi.outputs[0].sent[-1] == [0xB0, 11, 45]
        assert rtmidi.outputs[1].sent[-1] == [0xB0, 11, 45]
    finally:
        service.shutdown()


def test_voice_messages_use_reserved_channels_and_host_events_sync_state(tmp_path):
    app = QCoreApplication.instance() or QCoreApplication([])
    service = MidiService(
        OrganService(tmp_path / "organizer.json"),
        rtmidi_module=FakeRtMidi(["ORGANizer"]),
    )
    received = []
    received_event = threading.Event()

    def on_voice_state(voice_id, enabled):
        received.append((voice_id, enabled))
        received_event.set()

    service.voice_state_received.connect(on_voice_state)
    try:
        service.driver.start()
        service._send_voice_state(0, True)
        service._send_voice_state(128, True)
        service._send_voice_state(255, False)

        assert service.driver._virtual_output.sent == [
            [0x9D, 0, 100],
            [0x9E, 0, 100],
            [0x8E, 127, 0],
        ]

        service.driver._virtual_input.fire([0x9D, 5, 0])
        deadline = time.monotonic() + 1
        while not received_event.is_set() and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.005)

        assert received == [(5, False)]
        assert service.driver._virtual_output.sent == [
            [0x9D, 0, 100],
            [0x9E, 0, 100],
            [0x8E, 127, 0],
        ]
    finally:
        service.shutdown()


def test_combination_endpoint_uses_its_reserved_virtual_channel(tmp_path):
    organ_service = OrganService(tmp_path / "organizer.json")
    organ_service.add_controller(
        "Combinations", "Combinations", "combination-device", note=64
    )
    service = MidiService(
        organ_service, rtmidi_module=FakeRtMidi(["Device"])
    )
    try:
        assert service._preferred_channel("combination-device") == 13
        try:
            service.validate_channel_assignment("other-device", 13)
        except ValueError as exc:
            assert "reserved" in str(exc)
        else:
            raise AssertionError("Expected combination channel to be reserved")
    finally:
        service.shutdown()
