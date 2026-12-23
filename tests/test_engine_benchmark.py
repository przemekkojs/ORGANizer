"""Acceptance benchmark for the queue-driven engine (zero loss, low latency)."""
import time

from midi import MidiCommunicationDriver, MidiDevice
from midi.messages import ControlKey
from tests.fakes import FakeRtMidi
from tests.test_communication_driver import wait_for

INPUT = "ORGANizer-Input 9"
OUTPUT = "ORGANizer-Output 10"
HOST = "host"


def build(tmp_path, confirmers=None):
    ports = (INPUT, OUTPUT, "Keys")
    rtmidi = FakeRtMidi(list(ports), list(ports))
    driver = MidiCommunicationDriver(
        config_path=tmp_path / "midi.json",
        rtmidi_module=rtmidi,
        confirmation_timeout=600.0,
    )
    driver.register_device(MidiDevice("Keys", "keys", rtmidi_module=rtmidi), channel=3)
    confirmers = confirmers or {}
    driver.set_control_confirmers(lambda key: set(confirmers.get(key, ())))
    driver.start()
    (host_out,) = rtmidi.outputs_opened_on(OUTPUT)
    return rtmidi, driver, host_out


def pace(start, index, rate):
    """Wait (yielding the GIL) until message ``index`` is due at ``rate`` msg/s."""
    due = start + index / rate
    while True:
        remaining = due - time.perf_counter()
        if remaining <= 0:
            return
        # Real sleeps keep the core idle and the GIL free for the engine
        # threads; only the final sub-0.5 ms is a GIL-yielding spin.
        time.sleep(0.0005 if remaining > 0.0005 else 0)


def key_event(index, velocity=100):
    """Keyboard message ``index``: each key is pressed, then released. The
    driver counts held keys, so an unreleased key would send nothing again."""
    note = 20 + (index // 2) % 80
    if index % 2:
        return [0x80, note, 0]
    return [0x90, note, velocity]


def test_no_loss_at_1000_msgs_per_second_mixed(tmp_path):
    couplers = {ControlKey("note", 12, n): {HOST} for n in range(100)}
    rtmidi, driver, host_out = build(tmp_path, couplers)
    try:
        total = 3000
        expected_device = []  # keyboard notes and CCs, as they must appear
        expected_couplers = []
        coupler_count = 0
        key_count = 0
        start = time.perf_counter()
        for i in range(total):
            pace(start, i, 1000)
            if i % 25 == 24 and coupler_count < 100:
                n = coupler_count
                coupler_count += 1
                driver.request_change(ControlKey("note", 12, n), 1, 0)
                expected_couplers.append([0x9B, n, 100])
            elif i % 10 == 9:
                msg = [0xB0, 1, i % 128]  # CC
                rtmidi.fire_port("Keys", msg)
                expected_device.append([0xB2, 1, i % 128])
            else:
                msg = key_event(key_count, 1 + i % 127)
                key_count += 1
                rtmidi.fire_port("Keys", msg)
                expected_device.append([msg[0] | 2, msg[1], msg[2]])
        assert coupler_count == 100

        want = len(expected_device) + len(expected_couplers)
        assert wait_for(lambda: len(host_out.sent) >= want, timeout=5.0)
        sent = list(host_out.sent)
        assert len(sent) == want  # nothing lost, nothing duplicated
        assert [m for m in sent if (m[0] & 0x0F) == 2] == expected_device
        assert [m for m in sent if (m[0] & 0x0F) == 0x0B] == expected_couplers
        assert driver.output_overflow_count == 0
        assert driver.input_overflow_count == 0
    finally:
        driver.stop()


def test_keyboard_path_p99_under_2ms(tmp_path):
    rtmidi, driver, host_out = build(tmp_path)
    try:
        count = 5000
        enqueued = {}
        original_enqueue = driver._enqueue_input

        def stamped_enqueue(item):
            enqueued[len(enqueued)] = time.perf_counter()
            original_enqueue(item)

        driver._enqueue_input = stamped_enqueue
        # The device sink was bound at register time; rebind to the wrapper.
        driver._devices["keys"]._set_driver_sink(driver._enqueue_device_message)

        sent_at = []
        original_send = host_out.send_message

        def stamped_send(message):
            sent_at.append(time.perf_counter())
            original_send(message)

        host_out.send_message = stamped_send

        start = time.perf_counter()
        for i in range(count):
            pace(start, i, 1000)
            rtmidi.fire_port("Keys", key_event(i))
        assert wait_for(lambda: len(sent_at) >= count, timeout=5.0)
        assert len(enqueued) == count and len(sent_at) == count  # all measured

        latencies = sorted(s - e for s, e in zip(sent_at, (enqueued[i] for i in range(count))))
        p99 = latencies[int(count * 0.99)]
        assert p99 < 0.002, f"p99={p99 * 1000:.3f} ms, max={latencies[-1] * 1000:.3f} ms"
        assert driver.output_overflow_count == 0
    finally:
        driver.stop()
