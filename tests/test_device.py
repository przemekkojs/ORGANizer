from concurrent.futures import ThreadPoolExecutor
from threading import Event, Thread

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


def test_device_discovery_keeps_input_and_output_ports_independent():
    rtmidi = FakeRtMidi(
        input_ports=["Keyboard", "Input Only"],
        output_ports=["Keyboard", "Output Only"],
    )

    devices = MidiDevice.available_devices(rtmidi)

    assert [(item.input_name, item.output_name) for item in devices] == [
        ("Keyboard", None),
        ("Input Only", None),
        (None, "Keyboard"),
        (None, "Output Only"),
    ]
    assert len({item.device_id for item in devices}) == 4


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

    assert device.input_connected
    assert not device.output_connected
    assert received == [[0x90, 60, 100]]
    assert device.get_messages() == [[0x90, 60, 100]]


def test_input_and_output_resolve_indices_independently_and_disconnect_independently():
    rtmidi = FakeRtMidi(
        input_ports=["Arduino Leonardo 1", "Other Input"],
        output_ports=["Other Output", "Arduino Leonardo 3"],
    )
    device = MidiDevice(
        "Arduino Leonardo",
        "leonardo",
        input_name="Arduino Leonardo 1",
        output_name="Arduino Leonardo 3",
        rtmidi_module=rtmidi,
    )
    device.connect()

    assert rtmidi.inputs[0].opened_port == 0
    assert rtmidi.outputs[0].opened_port == 1
    assert device.input_connected
    assert device.output_connected

    device.disconnect_input()
    assert not device.input_connected
    assert device.output_connected
    device.send_message([0x90, 60, 100])
    assert rtmidi.outputs[0].sent == [[0x90, 60, 100]]

    device.connect_input()
    device.disconnect_output()
    assert device.input_connected
    assert not device.output_connected
    rtmidi.inputs[1].fire([0x90, 61, 100])
    assert device.get_messages() == [[0x90, 61, 100]]


def test_output_only_device_connects_without_an_input_endpoint():
    rtmidi = FakeRtMidi(input_ports=[], output_ports=["Output"])
    device = MidiDevice(
        "Output",
        "output-only",
        input_enabled=False,
        output_enabled=True,
        output_name="Output",
        rtmidi_module=rtmidi,
    )

    device.connect()
    device.send_message([0x90, 60, 100])

    assert not device.input_connected
    assert device.output_connected
    assert rtmidi.outputs[0].opened_port == 0
    assert rtmidi.outputs[0].sent == [[0x90, 60, 100]]


def test_missing_output_does_not_prevent_configured_input_from_connecting():
    rtmidi = FakeRtMidi(
        input_ports=["Input"],
        output_ports=[],
    )
    device = MidiDevice(
        "Logical Device",
        "logical",
        input_name="Input",
        output_name="Unavailable Output",
        rtmidi_module=rtmidi,
    )

    try:
        device.connect()
    except DeviceConnectionError:
        pass
    else:
        raise AssertionError("Expected the missing output endpoint to be reported")

    assert device.input_connected
    assert not device.output_connected


def test_stale_input_callback_is_ignored_after_reconnect():
    rtmidi = FakeRtMidi(input_ports=["Input"], output_ports=[])
    device = MidiDevice(
        "Input",
        "input",
        input_name="Input",
        input_enabled=True,
        output_enabled=False,
        rtmidi_module=rtmidi,
    )
    device.connect_input()
    stale_callback = rtmidi.inputs[0].callback
    device.disconnect_input()
    device.connect_input()

    stale_callback(([0x90, 60, 100], 0.0))
    rtmidi.inputs[1].fire([0x90, 61, 100])

    assert device.get_messages() == [[0x90, 61, 100]]


def test_output_disconnect_waits_for_in_flight_transmission():
    rtmidi = FakeRtMidi(input_ports=[], output_ports=["Output"])
    device = MidiDevice(
        "Output",
        "output",
        input_enabled=False,
        output_name="Output",
        rtmidi_module=rtmidi,
    )
    device.connect_output()
    port = rtmidi.outputs[0]
    original_send = port.send_message
    send_started = Event()
    finish_send = Event()
    disconnected = Event()

    def blocked_send(message):
        send_started.set()
        if not finish_send.wait(1):
            raise TimeoutError("Test transmission was not released")
        original_send(message)

    port.send_message = blocked_send
    sender = Thread(target=device.send_message, args=([0x90, 60, 100],))
    closer = Thread(
        target=lambda: (device.disconnect_output(), disconnected.set())
    )
    sender.start()
    assert send_started.wait(1)
    closer.start()
    try:
        assert not disconnected.wait(0.05)
    finally:
        finish_send.set()
        sender.join(timeout=1)
        closer.join(timeout=1)

    assert not sender.is_alive()
    assert not closer.is_alive()
    assert disconnected.is_set()
    assert not device.output_connected
