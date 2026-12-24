"""Driver note tap: post-coupler virtual Note On/Off on ordinary channels."""

import time

from midi import MidiCommunicationDriver, MidiDevice, MidiDriver
from midi.messages import ControlKey
from tests.fakes import FakeRtMidi

INPUT = "ORGANizer-Input 9"
OUTPUT = "ORGANizer-Output 10"


def wait_for(predicate, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.005)
    return predicate()


def make_base(tmp_path, ports=("A", "B")):
    """Base driver with no loopMIDI port: the virtual output is unavailable."""
    rtmidi = FakeRtMidi(list(ports), list(ports))
    driver = MidiDriver(config_path=tmp_path / "midi.json", rtmidi_module=rtmidi)
    device_a = MidiDevice("A", "a", rtmidi_module=rtmidi)
    device_b = MidiDevice("B", "b", rtmidi_module=rtmidi)
    driver.register_device(device_a, channel=1)
    driver.register_device(device_b, channel=2)
    return rtmidi, driver, device_a, device_b


def make_comm(tmp_path, ports=(INPUT, OUTPUT, "A", "B")):
    rtmidi = FakeRtMidi(list(ports), list(ports))
    driver = MidiCommunicationDriver(
        config_path=tmp_path / "midi.json", rtmidi_module=rtmidi
    )
    device_a = MidiDevice("A", "a", rtmidi_module=rtmidi)
    device_b = MidiDevice("B", "b", rtmidi_module=rtmidi)
    driver.register_device(device_a, channel=3)
    driver.register_device(device_b, channel=5)
    return rtmidi, driver, device_a, device_b


def test_device_note_reports_logical_channel_and_note(tmp_path):
    _, driver, device_a, device_b = make_base(tmp_path)
    calls = []
    driver.add_virtual_note_listener(lambda *args: calls.append(args))

    driver.process_device_message(device_a, [0x90, 60, 100])
    driver.process_device_message(device_b, [0x90, 62, 90])
    driver.process_device_message(device_a, [0x80, 60, 0])

    assert calls == [(1, 60, True), (2, 62, True), (1, 60, False)]


def test_base_driver_without_virtual_output_still_reports(tmp_path):
    _, driver, device_a, _ = make_base(tmp_path)
    driver.start()
    try:
        assert not driver.virtual_output_available
        calls = []
        driver.add_virtual_note_listener(lambda *args: calls.append(args))
        driver.process_device_message(device_a, [0x90, 64, 100])
        assert calls == [(1, 64, True)]
    finally:
        driver.stop()


def test_communication_driver_without_output_port_reports(tmp_path):
    _, driver, device_a, _ = make_comm(tmp_path, ports=("A", "B"))
    driver.start()
    try:
        assert not driver._virtual_output_available
        calls = []
        driver.add_virtual_note_listener(lambda *args: calls.append(args))
        driver.process_device_message(device_a, [0x90, 65, 100])
        assert calls == [(3, 65, True)]
    finally:
        driver.stop()


def test_communication_driver_reports_each_note_once_when_sent(tmp_path):
    rtmidi, driver, _, _ = make_comm(tmp_path)
    calls = []
    driver.add_virtual_note_listener(lambda *args: calls.append(args))
    driver.start()
    try:
        rtmidi.fire_port("A", [0x90, 60, 100])
        (out,) = rtmidi.outputs_opened_on(OUTPUT)
        assert wait_for(lambda: out.sent == [[0x92, 60, 100]])
        time.sleep(0.05)
        assert calls == [(3, 60, True)]
    finally:
        driver.stop()


def test_reserved_channels_and_non_note_messages_are_ignored(tmp_path):
    _, driver, device_a, _ = make_comm(tmp_path, ports=("A", "B"))
    calls = []
    driver.add_virtual_note_listener(lambda *args: calls.append(args))

    # The keyboard send path (device input after couplers) filters too.
    for channel in (12, 13, 14, 15):
        driver._send_keyboard_message([0x90 | (channel - 1), 10, 1])
        driver._send_keyboard_message([0x80 | (channel - 1), 10, 0])
    driver._send_keyboard_message([0xB0, 7, 100])  # CC, channel 1
    driver._send_keyboard_message([0xC0, 3])  # program change
    driver._send_keyboard_message([0xE0, 0, 64])  # pitch bend
    driver.process_device_message(device_a, [0xB0, 7, 90])
    assert calls == []

    driver._send_keyboard_message([0x9F, 40, 100])  # channel 16 is ordinary
    driver._send_keyboard_message([0x9A, 41, 100])  # channel 11
    assert calls == [(16, 40, True), (11, 41, True)]


def test_reserved_channels_are_ignored_by_base_driver(tmp_path):
    _, driver, _, _ = make_base(tmp_path)
    calls = []
    driver.add_virtual_note_listener(lambda *args: calls.append(args))
    driver._send_keyboard_message([0x9B, 10, 1])  # channel 12
    driver._send_keyboard_message([0x9D, 10, 1])  # channel 14
    driver._send_keyboard_message([0x9E, 10, 1])  # channel 15
    assert calls == []


def test_engine_control_notes_on_keyboard_channel_are_not_reported(tmp_path):
    # A host-confirmed General / controller toggle / Combination pulse on
    # channel 1 must not sound keyboard 1.
    rtmidi, driver, _, _ = make_comm(tmp_path)
    general = ControlKey("note", 1, 36)
    driver.set_control_confirmers(lambda key: {"host"} if key == general else set())
    calls = []
    driver.add_virtual_note_listener(lambda *args: calls.append(args))
    driver.start()
    try:
        (out,) = rtmidi.outputs_opened_on(OUTPUT)
        driver.request_change(general, 1, 0)
        assert wait_for(lambda: [0x90, 36, 100] in out.sent)
        driver.send_unconfirmed(general, 0, {"host"})  # e.g. notify_off
        assert wait_for(lambda: [0x80, 36, 0] in out.sent)
        driver._send_virtual_message([0x90, 37, 100])  # rollback/feedback path
        assert wait_for(lambda: [0x90, 37, 100] in out.sent)
        time.sleep(0.05)
        assert calls == []
    finally:
        driver.stop()


def test_public_send_virtual_message_is_not_reported(tmp_path):
    for make in (make_base, make_comm):
        _, driver, _, _ = make(tmp_path / make.__name__)
        calls = []
        driver.add_virtual_note_listener(lambda *args: calls.append(args))
        driver.send_virtual_message([0x90, 60, 100])
        driver.send_virtual_message([0x80, 60, 0])
        assert calls == []


def test_coupler_retarget_reports_held_note_on_and_off(tmp_path):
    _, driver, _, device_b = make_comm(tmp_path, ports=("A", "B"))
    driver.set_channel_couplers([("b", "b", 0)])
    calls = []
    driver.add_virtual_note_listener(lambda *args: calls.append(args))

    driver.process_device_message(device_b, [0x90, 60, 100])  # held on B
    assert calls == [(5, 60, True)]
    calls.clear()

    # A/B engaged while the key is held: B's note also sounds on A.
    driver.set_channel_couplers([("b", "b", 0), ("a", "b", 0)])
    assert calls == [(3, 60, True)]
    calls.clear()

    driver.set_channel_couplers([("b", "b", 0)])  # disengaged, still held
    assert calls == [(3, 60, False)]
    calls.clear()

    driver.process_device_message(device_b, [0x80, 60, 0])
    assert calls == [(5, 60, False)]


def test_note_on_velocity_zero_is_off(tmp_path):
    _, driver, device_a, _ = make_base(tmp_path)
    calls = []
    driver.add_virtual_note_listener(lambda *args: calls.append(args))
    driver.process_device_message(device_a, [0x90, 60, 100])
    driver.process_device_message(device_a, [0x90, 60, 0])
    assert calls == [(1, 60, True), (1, 60, False)]


def test_coupled_note_reports_every_target_channel(tmp_path):
    _, driver, device_a, device_b = make_comm(tmp_path, ports=("A", "B"))
    # Coupler a/b: playing B (channel 5) also plays on A (channel 3).
    driver.set_channel_couplers([("a", "b", 0)])
    calls = []
    driver.add_virtual_note_listener(lambda *args: calls.append(args))

    driver.process_device_message(device_b, [0x90, 60, 100])
    driver.process_device_message(device_b, [0x80, 60, 0])

    assert sorted(calls[:2]) == [(3, 60, True), (5, 60, True)]
    assert sorted(calls[2:]) == [(3, 60, False), (5, 60, False)]
    assert len(calls) == 4


def test_remover_stops_callbacks(tmp_path):
    _, driver, device_a, _ = make_base(tmp_path)
    calls = []
    other = []
    remove = driver.add_virtual_note_listener(lambda *args: calls.append(args))
    driver.add_virtual_note_listener(lambda *args: other.append(args))
    driver.process_device_message(device_a, [0x90, 60, 100])
    remove()
    remove()  # idempotent
    driver.process_device_message(device_a, [0x80, 60, 0])
    assert calls == [(1, 60, True)]
    assert other == [(1, 60, True), (1, 60, False)]


def test_raising_listener_does_not_break_sending(tmp_path):
    rtmidi, driver, _, _ = make_comm(tmp_path)
    calls = []

    def boom(*args):
        raise RuntimeError("listener failure")

    driver.add_virtual_note_listener(boom)
    driver.add_virtual_note_listener(lambda *args: calls.append(args))
    driver.start()
    try:
        rtmidi.fire_port("A", [0x90, 60, 100])
        (out,) = rtmidi.outputs_opened_on(OUTPUT)
        assert wait_for(lambda: out.sent == [[0x92, 60, 100]])
        assert calls == [(3, 60, True)]
    finally:
        driver.stop()


def test_raising_listener_does_not_raise_from_base_driver(tmp_path):
    _, driver, device_a, _ = make_base(tmp_path)

    def boom(*args):
        raise RuntimeError("listener failure")

    driver.add_virtual_note_listener(boom)
    driver.process_device_message(device_a, [0x90, 60, 100])  # must not raise


def test_communication_driver_filter_consumes_port_messages(tmp_path):
    rtmidi, driver, _, _ = make_comm(tmp_path)
    calls = []
    driver.add_virtual_note_listener(lambda *args: calls.append(args))
    driver.set_message_filter(lambda device_id, m: m[1] == 60)
    driver.start()
    try:
        rtmidi.fire_port("A", [0x90, 60, 100])
        rtmidi.fire_port("A", [0x90, 61, 100])
        (out,) = rtmidi.outputs_opened_on(OUTPUT)
        assert wait_for(lambda: out.sent == [[0x92, 61, 100]])
        time.sleep(0.05)
        assert out.sent == [[0x92, 61, 100]]
        assert calls == [(3, 61, True)]
    finally:
        driver.stop()
