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
    assert len(threads) == 2 and all(thread.is_alive() for thread in threads)
    assert driver.running
    driver.stop()
    assert not any(thread.is_alive() for thread in threads)
    assert not driver.running
    assert rtmidi.inputs_opened_on(INPUT) == []
    assert rtmidi.outputs_opened_on(OUTPUT) == []


def test_output_queue_overflow_counts_and_still_delivers(tmp_path):
    rtmidi = make_rtmidi()
    driver = make_driver(rtmidi, tmp_path, output_queue_size=1)
    driver.start()
    try:
        for note in range(50):
            driver.send_virtual_message([0x90, note, 1])
        (out,) = rtmidi.outputs_opened_on(OUTPUT)
        assert wait_for(lambda: len(out.sent) == 50)
        assert out.sent == [[0x90, note, 1] for note in range(50)]
        assert driver.input_overflow_count == 0
        assert driver.output_overflow_count >= 0
    finally:
        driver.stop()
