import json
import time
from types import SimpleNamespace

import pytest

from midi import (
    InvalidChannelAssignment,
    MidiDevice,
    MidiDriver,
    RoutingError,
)
from tests.fakes import FakeRtMidi


def make_devices(rtmidi, config_path=None):
    driver = MidiDriver(config_path=config_path, rtmidi_module=rtmidi)
    device_a = MidiDevice("A", "a", rtmidi_module=rtmidi)
    device_b = MidiDevice("B", "b", rtmidi_module=rtmidi)
    driver.register_device(device_a, channel=1)
    driver.register_device(device_b, channel=2)
    return driver, device_a, device_b


def test_register_assign_and_swap_channels_atomically(tmp_path):
    rtmidi = FakeRtMidi(["A", "B"])
    driver, device_a, device_b = make_devices(rtmidi, tmp_path / "midi.json")

    with pytest.raises(InvalidChannelAssignment):
        driver.assign_channel(device_a, 2)
    with pytest.raises(InvalidChannelAssignment):
        driver.assign_channel(device_a, 17)

    driver.swap_channels(device_a, device_b)

    assert driver.assignments == {"a": 2, "b": 1}
    stored = json.loads((tmp_path / "midi.json").read_text(encoding="utf-8"))
    assert stored["devices"]["a"]["channel"] == 2


def test_unregistered_device_keeps_its_reserved_channel(tmp_path):
    rtmidi = FakeRtMidi(["A", "B"])
    driver, device_a, _ = make_devices(rtmidi, tmp_path / "midi.json")
    driver.unregister_device(device_a)

    with pytest.raises(InvalidChannelAssignment):
        driver.register_device(MidiDevice("Other", "other"), channel=1)
    driver.register_device(MidiDevice("Other", "other"))

    assert driver.assignments == {"b": 2, "other": 3}


def test_driver_rejects_more_than_sixteen_channel_assignments(tmp_path):
    driver = MidiDriver(config_path=tmp_path / "midi.json")
    for index in range(16):
        driver.register_device(MidiDevice(f"Device {index}", f"device-{index}"))

    with pytest.raises(InvalidChannelAssignment, match="All 16"):
        driver.register_device(MidiDevice("Seventeenth", "device-16"))


def test_driver_rejects_routes_to_unregistered_devices(tmp_path):
    rtmidi = FakeRtMidi(["A"])
    driver, device_a, _ = make_devices(rtmidi, tmp_path / "midi.json")

    with pytest.raises(RoutingError):
        driver.router.add_route(device_a, "missing")


def test_assignments_routes_and_settings_restore_after_reconnect(tmp_path):
    path = tmp_path / "midi.json"
    first_rtmidi = FakeRtMidi(["A", "B"])
    driver, device_a, device_b = make_devices(first_rtmidi, path)
    driver.swap_channels(device_a, device_b)
    driver.set_couple_up(device_a, True)
    driver.router.add_route(device_a, device_b)
    driver.set_midi_through(True)

    reconnected_rtmidi = FakeRtMidi(
        input_ports=["B", "A"],
        output_ports=["B", "A"],
    )
    restored = MidiDriver(config_path=path, rtmidi_module=reconnected_rtmidi)
    restored_a = MidiDevice("A", "a", rtmidi_module=reconnected_rtmidi)
    restored_b = MidiDevice("B", "b", rtmidi_module=reconnected_rtmidi)
    restored.register_device(restored_a)
    restored.register_device(restored_b)

    assert restored.assignments == {"a": 2, "b": 1}
    assert restored.router.midi_through
    assert restored.router.routes[0].source_id == "a"
    assert restored.router.routes[0].destination_id == "b"
    assert restored._couple_up["a"]

    restored.start()
    try:
        assert reconnected_rtmidi.inputs[1].opened_port == 1
        assert reconnected_rtmidi.inputs[2].opened_port == 0
    finally:
        restored.stop()


def test_octave_interval_change_is_persisted(tmp_path):
    path = tmp_path / "midi.json"
    rtmidi = FakeRtMidi(["A"])
    driver = MidiDriver(config_path=path, rtmidi_module=rtmidi)
    driver.register_device(MidiDevice("A", "a", rtmidi_module=rtmidi), channel=1)
    driver.set_octave_interval(7)

    restored = MidiDriver(config_path=path, rtmidi_module=rtmidi)

    assert restored.octave_interval == 7


def test_route_enablement_change_is_persisted(tmp_path):
    path = tmp_path / "midi.json"
    rtmidi = FakeRtMidi(["A", "B"])
    driver, device_a, device_b = make_devices(rtmidi, path)
    route = driver.router.add_route(device_a, device_b)

    driver.router.disable_route(route)

    restored = MidiDriver(config_path=path, rtmidi_module=rtmidi)
    assert restored.router.routes[0].enabled is False


def test_midi_through_forwards_original_without_octave_coupling_leaking(tmp_path):
    rtmidi = FakeRtMidi(["A", "B"])
    driver, device_a, device_b = make_devices(rtmidi, tmp_path / "midi.json")
    driver.router.add_route(device_a, device_b)
    driver.set_midi_through(True)
    driver.set_couple_up(device_a, True)
    driver.set_couple_down(device_a, True)
    driver.start()
    try:
        driver.process_device_message(device_a, [0x90, 64, 100])

        assert rtmidi.outputs[0].sent == [
            [0x90, 52, 100],
            [0x90, 64, 100],
            [0x90, 76, 100],
        ]
        assert rtmidi.outputs[2].sent == [[0x91, 64, 100]]
        rtmidi.outputs[0].sent.clear()
        driver.process_device_message(device_b, [0x91, 64, 100])
        assert rtmidi.outputs[0].sent == [[0x91, 64, 100]]
    finally:
        driver.stop()


def test_note_off_uses_notes_generated_at_note_on_and_zero_velocity_is_note_off(
    tmp_path,
):
    rtmidi = FakeRtMidi(["A"])
    driver = MidiDriver(config_path=tmp_path / "midi.json", rtmidi_module=rtmidi)
    device = MidiDevice("A", "a", rtmidi_module=rtmidi)
    driver.register_device(device, channel=1)
    driver.set_couple_up(device, True)
    driver.start()
    try:
        driver.process_device_message(device, [0x90, 64, 100])
        driver.set_couple_up(device, False)
        driver.process_device_message(device, [0x90, 64, 0])

        assert rtmidi.outputs[0].sent == [
            [0x90, 64, 100],
            [0x90, 76, 100],
            [0x90, 64, 0],
            [0x90, 76, 0],
        ]
    finally:
        driver.stop()


def test_explicit_note_off_pairs_octave_note_and_preserves_velocity(tmp_path):
    rtmidi = FakeRtMidi(["A"])
    driver = MidiDriver(config_path=tmp_path / "midi.json", rtmidi_module=rtmidi)
    device = MidiDevice("A", "a", rtmidi_module=rtmidi)
    driver.register_device(device, channel=1)
    driver.set_couple_down(device, True)
    driver.start()
    try:
        driver.process_device_message(device, [0x90, 64, 100])
        driver.set_couple_down(device, False)
        driver.process_device_message(device, [0x80, 64, 37])
        driver.process_device_message(device, [0x80, 65, 37])

        assert rtmidi.outputs[0].sent == [
            [0x90, 52, 100],
            [0x90, 64, 100],
            [0x80, 52, 37],
            [0x80, 64, 37],
            [0x80, 65, 37],
        ]
    finally:
        driver.stop()


def test_coupling_respects_note_range_and_keeps_other_messages_unchanged(tmp_path):
    rtmidi = FakeRtMidi(["A"])
    driver = MidiDriver(config_path=tmp_path / "midi.json", rtmidi_module=rtmidi)
    device = MidiDevice("A", "a", rtmidi_module=rtmidi)
    driver.register_device(device, channel=1)
    driver.set_couple_up(device, True)
    driver.set_couple_down(device, True)
    driver.start()
    try:
        driver.process_device_message(device, [0x90, 120, 100])
        driver.process_device_message(device, [0xB0, 7, 100])

        assert rtmidi.outputs[0].sent == [
            [0x90, 108, 100],
            [0x90, 120, 100],
            [0xB0, 7, 100],
        ]
    finally:
        driver.stop()


def test_channel_mapping_restores_last_physical_channel(tmp_path):
    rtmidi = FakeRtMidi(["A"])
    driver = MidiDriver(config_path=tmp_path / "midi.json", rtmidi_module=rtmidi)
    device = MidiDevice("A", "a", rtmidi_module=rtmidi)
    driver.register_device(device, channel=3)
    driver.start()
    try:
        driver.process_device_message(device, [0x95, 60, 90])
        driver.process_external_message([0x92, 61, 80])

        assert rtmidi.outputs[0].sent == [[0x92, 60, 90]]
        assert rtmidi.outputs[1].sent == [[0x95, 61, 80]]
    finally:
        driver.stop()


def test_driver_callback_processing_does_not_block_and_preserves_messages(tmp_path):
    rtmidi = FakeRtMidi(["A"])
    driver = MidiDriver(config_path=tmp_path / "midi.json", rtmidi_module=rtmidi)
    device = MidiDevice("A", "a", rtmidi_module=rtmidi)
    driver.register_device(device, channel=1)
    driver.start()
    try:
        rtmidi.inputs[1].fire([0x90, 60, 90])
        deadline = time.monotonic() + 1
        while not rtmidi.outputs[0].sent and time.monotonic() < deadline:
            time.sleep(0.005)

        assert rtmidi.outputs[0].sent == [[0x90, 60, 90]]
        assert device.get_messages() == [[0x90, 60, 90]]
    finally:
        driver.stop()


def test_virtual_port_failure_does_not_prevent_driver_startup():
    driver = MidiDriver(rtmidi_module=FakeRtMidi(virtual_supported=False))

    driver.start()
    try:
        assert driver.running
        assert driver.virtual_midi_error is not None
        assert not driver.virtual_input_available
        assert not driver.virtual_output_available
    finally:
        driver.stop()


def test_native_virtual_endpoints_are_not_discovered_as_physical_devices():
    rtmidi = FakeRtMidi(
        input_ports=["ORGANizer: ORGANizer Input", "Keyboard"],
        output_ports=["ORGANizer: ORGANizer Output", "Keyboard"],
    )
    driver = MidiDriver(rtmidi_module=rtmidi)

    assert [item.name for item in driver.available_devices()] == ["Keyboard"]


def test_native_backend_replaces_rtmidi_virtual_ports():
    class FakeNativeBackend:
        def __init__(self):
            self.status = SimpleNamespace(
                backend="test native",
                initialized=True,
                running=False,
                input_available=True,
                output_available=True,
                errors=[],
                limitations=[],
            )
            self.sent = []

        def start(self):
            self.status.running = True

        def stop(self):
            self.status.running = False

        def send(self, message):
            self.sent.append(message)

        def receive(self):
            return []

    backend = FakeNativeBackend()
    native_module = SimpleNamespace(create_backend=lambda: backend)
    rtmidi = FakeRtMidi()
    driver = MidiDriver(rtmidi_module=rtmidi, native_midi_module=native_module)

    driver.start()
    try:
        driver._send_virtual_message([0x90, 60, 100])
        assert backend.sent == [bytes([0x90, 60, 100])]
        assert rtmidi.outputs == []
        assert driver.virtual_input_available
        assert driver.virtual_output_available
    finally:
        driver.stop()
