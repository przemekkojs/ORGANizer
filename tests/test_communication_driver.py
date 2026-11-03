import json
import threading
import time

from midi import MidiCommunicationDriver, MidiDevice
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


def make_rtmidi(inputs=(INPUT, OUTPUT, "ORGANizer 8"), outputs=None):
    return FakeRtMidi(list(inputs), list(outputs if outputs is not None else inputs))


def make_driver(rtmidi, tmp_path, **kwargs):
    return MidiCommunicationDriver(
        config_path=tmp_path / "midi.json", rtmidi_module=rtmidi, **kwargs
    )


def test_opens_two_distinct_ports_by_name(tmp_path):
    rtmidi = make_rtmidi()
    driver = make_driver(rtmidi, tmp_path)
    driver.start()
    try:
        assert len(rtmidi.inputs_opened_on(INPUT)) == 1
        assert len(rtmidi.outputs_opened_on(OUTPUT)) == 1
        assert rtmidi.inputs_opened_on("ORGANizer 8") == []
        assert rtmidi.outputs_opened_on("ORGANizer 8") == []
        status = driver.virtual_midi_status
        assert status["input_port"] is True
        assert status["output_port"] is True
        assert driver.virtual_midi_error is None
    finally:
        driver.stop()


def test_exact_name_match_without_index_suffix(tmp_path):
    rtmidi = make_rtmidi(inputs=("ORGANizer", "ORGANizer-Input", "ORGANizer-Output"))
    driver = make_driver(rtmidi, tmp_path)
    driver.start()
    try:
        assert len(rtmidi.inputs_opened_on("ORGANizer-Input")) == 1
        assert len(rtmidi.outputs_opened_on("ORGANizer-Output")) == 1
        assert rtmidi.inputs_opened_on("ORGANizer") == []
    finally:
        driver.stop()


def test_sends_only_on_output_port_never_reads_it(tmp_path):
    rtmidi = make_rtmidi()
    driver = make_driver(rtmidi, tmp_path)
    driver.start()
    try:
        driver.send_virtual_message([0x90, 60, 100])
        (out,) = rtmidi.outputs_opened_on(OUTPUT)
        assert wait_for(lambda: out.sent == [[0x90, 60, 100]])
        assert rtmidi.inputs_opened_on(OUTPUT) == []
        assert rtmidi.outputs_opened_on(INPUT) == []
    finally:
        driver.stop()


def test_rtmidi_callback_only_enqueues(tmp_path):
    rtmidi = make_rtmidi(inputs=(INPUT, OUTPUT, "Keys"))
    driver = make_driver(rtmidi, tmp_path)
    device = MidiDevice("Keys", "keys", rtmidi_module=rtmidi)
    driver.register_device(device, channel=1)
    threads = []
    driver.add_external_message_listener(
        lambda message: threads.append(threading.current_thread().name)
    )
    driver.start()
    try:
        rtmidi.fire_port(INPUT, [0x90, 60, 100])
        assert wait_for(lambda: threads)
        assert threads == [driver.input_thread_name]
        assert threads[0] != threading.current_thread().name

        # Device input reaches the virtual output via the engine threads.
        rtmidi.fire_port("Keys", [0x90, 61, 100])
        (out,) = rtmidi.outputs_opened_on(OUTPUT)
        assert wait_for(lambda: [0x90, 61, 100] in out.sent)
        assert device.get_messages() == [[0x90, 61, 100]]
    finally:
        driver.stop()


def test_missing_input_port_reports_and_output_still_works(tmp_path):
    rtmidi = make_rtmidi(inputs=(OUTPUT,))
    driver = make_driver(rtmidi, tmp_path)
    driver.start()
    try:
        status = driver.virtual_midi_status
        assert status["input_port"] is False
        assert status["output_port"] is True
        assert "ORGANizer-Input" in driver.virtual_midi_error
        driver.send_virtual_message([0x90, 60, 1])
        (out,) = rtmidi.outputs_opened_on(OUTPUT)
        assert wait_for(lambda: out.sent == [[0x90, 60, 1]])
    finally:
        driver.stop()


def test_missing_output_port_reports_and_input_still_works(tmp_path):
    rtmidi = make_rtmidi(inputs=(INPUT,))
    driver = make_driver(rtmidi, tmp_path)
    received = []
    driver.add_external_message_listener(received.append)
    driver.start()
    try:
        status = driver.virtual_midi_status
        assert status["input_port"] is True
        assert status["output_port"] is False
        assert "ORGANizer-Output" in driver.virtual_midi_error
        driver.send_virtual_message([0x90, 60, 1])  # dropped silently, no raise
        rtmidi.fire_port(INPUT, [0xB0, 7, 64])
        assert wait_for(lambda: received == [[0xB0, 7, 64]])
    finally:
        driver.stop()


def test_old_single_port_config_migrates(tmp_path):
    path = tmp_path / "midi.json"
    path.write_text(
        json.dumps({"version": 1, "devices": {}, "virtual_port_name": "ORGANizer"}),
        encoding="utf-8",
    )
    driver = MidiCommunicationDriver(config_path=path, rtmidi_module=make_rtmidi())
    assert driver.configuration_error is None
    assert driver.input_port_name == "ORGANizer-Input"
    assert driver.output_port_name == "ORGANizer-Output"

    driver.set_octave_interval(7)  # forces a save
    stored = json.loads(path.read_text(encoding="utf-8"))
    assert stored["virtual_input_port_name"] == "ORGANizer-Input"
    assert stored["virtual_output_port_name"] == "ORGANizer-Output"
    assert "virtual_port_name" not in stored


def test_stop_joins_threads(tmp_path):
    rtmidi = make_rtmidi()
    driver = make_driver(rtmidi, tmp_path)
    driver.start()
    threads = driver._engine_threads()
    assert len(threads) == 3 and all(thread.is_alive() for thread in threads)
    assert driver.running
    driver.stop()
    assert not any(thread.is_alive() for thread in threads)
    assert not driver.running
    assert rtmidi.inputs_opened_on(INPUT) == []
    assert rtmidi.outputs_opened_on(OUTPUT) == []


def pause_output(out):
    gate = threading.Event()
    entered = threading.Event()
    original = out.send_message

    def send_message(message):
        entered.set()
        gate.wait(5)
        original(message)

    out.send_message = send_message
    return gate, entered


def test_output_queue_overflow_counts_and_still_delivers(tmp_path):
    rtmidi = make_rtmidi()
    driver = make_driver(rtmidi, tmp_path, output_queue_size=1)
    driver.start()
    try:
        (out,) = rtmidi.outputs_opened_on(OUTPUT)
        gate, entered = pause_output(out)
        driver.send_virtual_message([0x90, 0, 1])
        assert entered.wait(2)  # output thread now blocked inside the port
        sender = threading.Thread(
            target=lambda: [driver.send_virtual_message([0x90, n, 1]) for n in range(1, 20)]
        )
        sender.start()
        assert wait_for(lambda: driver.output_overflow_count >= 1)
        gate.set()
        sender.join(2)
        assert not sender.is_alive()
        assert wait_for(lambda: len(out.sent) == 20)
        assert out.sent == [[0x90, n, 1] for n in range(20)]
        assert driver.input_overflow_count == 0
    finally:
        driver.stop()


def test_stop_does_not_hang_on_blocked_sender_and_drops_late_sends(tmp_path):
    rtmidi = make_rtmidi()
    driver = make_driver(rtmidi, tmp_path, output_queue_size=1)
    driver.start()
    (out,) = rtmidi.outputs_opened_on(OUTPUT)
    gate, entered = pause_output(out)
    driver.send_virtual_message([0x90, 0, 1])
    assert entered.wait(2)
    driver.send_virtual_message([0x90, 1, 1])  # fills the queue
    sender = threading.Thread(target=driver.send_virtual_message, args=([0x90, 2, 1],))
    sender.start()
    assert wait_for(lambda: driver.output_overflow_count >= 1)
    stopper = threading.Thread(target=driver.stop)
    stopper.start()
    time.sleep(0.05)
    gate.set()
    stopper.join(3)
    sender.join(3)
    assert not stopper.is_alive() and not sender.is_alive()

    driver.send_virtual_message([0x90, 99, 1])  # after stop: dropped
    driver.start()
    try:
        (out2,) = rtmidi.outputs_opened_on(OUTPUT)
        driver.send_virtual_message([0x90, 100, 1])
        assert wait_for(lambda: [0x90, 100, 1] in out2.sent)
        assert all(message[1] not in (2, 99) for message in out2.sent)
    finally:
        driver.stop()


def test_stale_input_is_not_processed_after_restart(tmp_path):
    rtmidi = make_rtmidi()
    driver = make_driver(rtmidi, tmp_path)
    received = []
    driver.add_external_message_listener(received.append)
    driver.start()
    driver.stop()
    driver._enqueue_input(("input_port", None, [0xB0, 1, 1]))  # stale
    driver.start()
    try:
        rtmidi.fire_port(INPUT, [0xB0, 2, 2])
        assert wait_for(lambda: received)
        time.sleep(0.05)
        assert received == [[0xB0, 2, 2]]
    finally:
        driver.stop()


def test_input_loop_survives_dispatch_errors(tmp_path, monkeypatch):
    rtmidi = make_rtmidi()
    driver = make_driver(rtmidi, tmp_path)
    received = []
    calls = []

    def flaky(message):
        calls.append(message)
        if len(calls) == 1:
            raise KeyError("boom")
        received.append(message)

    monkeypatch.setattr(driver, "_dispatch_input_port_message", flaky)
    driver.start()
    try:
        rtmidi.fire_port(INPUT, [0xB0, 1, 1])
        rtmidi.fire_port(INPUT, [0xB0, 2, 2])
        assert wait_for(lambda: received == [[0xB0, 2, 2]])
    finally:
        driver.stop()


# -- Task 5: keyboard fast path and external-message routing ---------------


def make_keyboard_driver(tmp_path):
    rtmidi = make_rtmidi(inputs=(INPUT, OUTPUT, "A", "B"))
    driver = make_driver(rtmidi, tmp_path)
    device_a = MidiDevice("A", "a", rtmidi_module=rtmidi)
    device_b = MidiDevice("B", "b", rtmidi_module=rtmidi)
    driver.register_device(device_a, channel=3)
    driver.register_device(device_b, channel=5)
    return rtmidi, driver, device_a, device_b


def test_device_keyboard_note_goes_to_output_port_in_logical_channel(tmp_path):
    rtmidi, driver, _, _ = make_keyboard_driver(tmp_path)
    driver.start()
    try:
        rtmidi.fire_port("A", [0x90, 60, 100])  # physical channel 1
        (out,) = rtmidi.outputs_opened_on(OUTPUT)
        assert wait_for(lambda: out.sent == [[0x92, 60, 100]])  # logical 3
    finally:
        driver.stop()


def test_device_message_is_mirrored_to_mapped_devices_via_router(tmp_path):
    rtmidi, driver, device_a, device_b = make_keyboard_driver(tmp_path)
    driver.router.add_route(device_a, device_b)
    driver.set_midi_through(True)
    hook = []
    driver.on_input_message = hook.append
    driver.start()
    try:
        rtmidi.fire_port("A", [0x90, 61, 90])
        (b_out,) = rtmidi.outputs_opened_on("B")
        assert wait_for(lambda: b_out.sent == [[0x94, 61, 90]])
        time.sleep(0.05)
        assert hook == []
    finally:
        driver.stop()


def test_input_port_message_reaches_mapped_device_output(tmp_path):
    rtmidi, driver, _, _ = make_keyboard_driver(tmp_path)
    driver.start()
    try:
        rtmidi.fire_port(INPUT, [0x94, 64, 80])  # logical channel 5 -> B
        (b_out,) = rtmidi.outputs_opened_on("B")
        (a_out,) = rtmidi.outputs_opened_on("A")
        assert wait_for(lambda: b_out.sent == [[0x94, 64, 80]])
        assert a_out.sent == []
    finally:
        driver.stop()


def test_input_port_message_calls_hook_before_external_processing(tmp_path):
    rtmidi, driver, _, _ = make_keyboard_driver(tmp_path)
    order = []
    hook_threads = []

    def hook(message):
        hook_threads.append(threading.current_thread().name)
        order.append(("hook", message))

    driver.on_input_message = hook
    original = driver.process_external_message
    driver.process_external_message = lambda message: (
        order.append(("external", list(message))),
        original(message),
    )
    driver.start()
    try:
        rtmidi.fire_port(INPUT, [0x94, 64, 80])
        assert wait_for(lambda: len(order) == 2)
        assert order == [("hook", [0x94, 64, 80]), ("external", [0x94, 64, 80])]
        assert hook_threads == [driver.input_thread_name]
    finally:
        driver.stop()


def test_router_mirror_traffic_is_never_passed_to_confirmation_hook(tmp_path):
    # Structural guarantee: router mirror traffic goes only to physical device
    # outputs, never onto the Output port or the Input queue/hook.
    rtmidi, driver, device_a, device_b = make_keyboard_driver(tmp_path)
    driver.router.add_route(device_a, device_b)
    driver.set_midi_through(True)
    hook = []
    driver.on_input_message = hook.append
    driver.start()
    try:
        rtmidi.fire_port("A", [0x90, 62, 70])
        (out,) = rtmidi.outputs_opened_on(OUTPUT)
        (a_out,) = rtmidi.outputs_opened_on("A")
        (b_out,) = rtmidi.outputs_opened_on("B")
        assert wait_for(lambda: b_out.sent == [[0x94, 62, 70]])
        time.sleep(0.05)
        # Only the keyboard's own logical message is on the Output port;
        # the router-generated mirror (B's channel) never is.
        assert out.sent == [[0x92, 62, 70]]
        assert a_out.sent == []
        assert hook == []
        assert driver._input_queue.empty()
    finally:
        driver.stop()


def test_sysex_on_input_does_not_kill_thread(tmp_path):
    rtmidi, driver, _, _ = make_keyboard_driver(tmp_path)
    hook = []
    driver.on_input_message = hook.append
    driver.start()
    try:
        rtmidi.fire_port(INPUT, [0xF0, 0x7E, 0x7F, 0x06, 0x01, 0xF7])
        driver._enqueue_input(("input_port", None, ["x", None]))  # malformed
        driver._enqueue_input(("input_port", None, None))  # malformed
        driver._enqueue_input(("input_port", None, [300, 1, 1]))  # out of range
        rtmidi.fire_port(INPUT, [0x94, 65, 1])
        (b_out,) = rtmidi.outputs_opened_on("B")
        assert wait_for(lambda: [0x94, 65, 1] in b_out.sent)
        assert all(t.is_alive() for t in driver._engine_threads())
        assert [0x94, 65, 1] in hook
        assert ["x", None] not in hook and None not in hook
    finally:
        driver.stop()


def test_listener_exception_does_not_stop_input_thread(tmp_path):
    rtmidi, driver, _, _ = make_keyboard_driver(tmp_path)
    calls = []

    def bad_hook(message):
        calls.append(message)
        raise RuntimeError("hook failed")

    def bad_listener(message):
        raise RuntimeError("listener failed")

    driver.on_input_message = bad_hook
    driver.add_external_message_listener(bad_listener)
    driver.start()
    try:
        rtmidi.fire_port(INPUT, [0x94, 66, 1])
        rtmidi.fire_port(INPUT, [0x94, 67, 1])
        (b_out,) = rtmidi.outputs_opened_on("B")
        # Hook failure must not skip the external routing either.
        assert wait_for(lambda: b_out.sent == [[0x94, 66, 1], [0x94, 67, 1]])
        assert len(calls) == 2
        assert all(t.is_alive() for t in driver._engine_threads())
    finally:
        driver.stop()


def test_available_devices_hides_both_virtual_ports_by_exact_name(tmp_path):
    rtmidi = FakeRtMidi(
        input_ports=[INPUT, OUTPUT, "Pedal ORGANizer-Input Bridge", "Keyboard"],
        output_ports=[INPUT, OUTPUT, "Keyboard"],
    )
    driver = MidiCommunicationDriver(
        config_path=tmp_path / "midi.json", rtmidi_module=rtmidi
    )

    names = {
        (item.input_name, item.output_name) for item in driver.available_devices()
    }
    assert all(
        name not in {INPUT, OUTPUT} for pair in names for name in pair
    )
    assert any("Pedal ORGANizer-Input Bridge" in pair for pair in names)
    assert any("Keyboard" in pair for pair in names)


def test_input_overflow_count_is_exact_under_concurrent_drops(tmp_path):
    driver = MidiCommunicationDriver(
        config_path=tmp_path / "midi.json",
        rtmidi_module=FakeRtMidi([]),
        input_queue_size=1,
    )
    driver._enqueue_input(("input_port", None, [0x90, 1, 1]))  # fills it
    threads = [
        threading.Thread(
            target=lambda: [
                driver._enqueue_input(("input_port", None, [0x90, 1, 1]))
                for _ in range(2000)
            ]
        )
        for _ in range(8)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert driver.input_overflow_count == 16000
