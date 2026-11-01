from concurrent.futures import ThreadPoolExecutor

from midi import DeviceConnectionError, MidiDevice
from tests.fakes import FakeRtMidi


def test_device_connects_by_name_when_port_index_changes():
    rtmidi = FakeRtMidi(
        input_ports=["Other", "Keyboard"],
        output_ports=["Other", "Keyboard"],
    )
    device = MidiDevice("Keyboard", input_port=0, output_port=0, rtmidi_module=rtmidi)

    device.connect()

    assert device.connected
    assert rtmidi.inputs[0].opened_port == 1
    assert rtmidi.outputs[0].opened_port == 1


def test_device_buffers_messages_and_driver_receives_own_copy():
    rtmidi = FakeRtMidi(["Keyboard"])
    device = MidiDevice("Keyboard", rtmidi_module=rtmidi)
    device.connect()
    message = [0x90, 60, 100]

    rtmidi.inputs[0].fire(message)

    assert device.get_messages(clear=False) == [message]
    assert device.get_messages() == [message]
    assert device._get_driver_message() == message
    device.clear_messages()
    assert device.get_messages() == []


def test_device_send_requires_a_connected_output():
    device = MidiDevice("Missing", rtmidi_module=FakeRtMidi())

    try:
        device.send_message([0x90, 60, 100])
    except DeviceConnectionError as exc:
        assert "not connected" in str(exc)
    else:
        raise AssertionError("Expected an unavailable-device error")


def test_device_unavailable_port_raises_a_useful_error():
    device = MidiDevice("Missing", rtmidi_module=FakeRtMidi())

    try:
        device.connect()
    except DeviceConnectionError as exc:
        assert "unavailable" in str(exc)
    else:
        raise AssertionError("Expected an unavailable-device error")


def test_device_buffer_is_safe_for_concurrent_callback_writes():
    rtmidi = FakeRtMidi(["Keyboard"])
    device = MidiDevice("Keyboard", rtmidi_module=rtmidi)
    device.connect()
    callback = rtmidi.inputs[0].callback

    with ThreadPoolExecutor(max_workers=8) as executor:
        list(
            executor.map(
                lambda note: callback(([0x90, note % 128, 100], 0.0)),
                range(1000),
            )
        )

    assert len(device.get_messages()) == 1000
    assert sum(1 for _ in iter(device._get_driver_message, None)) == 1000


def test_device_discovery_pairs_ports_and_keeps_unpaired_endpoints():
    rtmidi = FakeRtMidi(
        input_ports=["Keyboard", "Input Only"],
        output_ports=["Keyboard", "Output Only"],
    )

    devices = MidiDevice.available_devices(rtmidi)

    assert [(item.input_name, item.output_name) for item in devices] == [
        ("Keyboard", "Keyboard"),
        ("Input Only", None),
        (None, "Output Only"),
    ]
    assert len({item.device_id for item in devices}) == 3


def test_input_only_device_can_connect_and_receive_messages():
    rtmidi = FakeRtMidi(input_ports=["Keyboard"], output_ports=[])
    device = MidiDevice(
        "Keyboard",
        "keyboard-input",
        input_name="Keyboard",
        input_enabled=True,
        output_enabled=False,
        rtmidi_module=rtmidi,
    )
    received = []
    device.add_message_listener(received.append)

    device.connect()
    rtmidi.inputs[0].fire([0x90, 60, 100])

    assert device.connected
    assert received == [[0x90, 60, 100]]
    assert device.get_messages() == [[0x90, 60, 100]]
