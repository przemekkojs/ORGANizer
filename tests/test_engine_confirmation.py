import pytest
import logging
import threading

from midi import MidiCommunicationDriver, MidiDevice
from midi.messages import ControlKey
from tests.fakes import FakeRtMidi
from tests.test_communication_driver import wait_for

INPUT = "ORGANizer-Input 9"
OUTPUT = "ORGANizer-Output 10"
HOST = "host"
DEV = "keys"

COUPLER = ControlKey("note", 12, 5)
VOICE = ControlKey("note", 14, 7)
SWELL = ControlKey("cc", 1, 7)


class FakeClock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


class Recorder:
    def __init__(self):
        self.applied = []
        self.timeouts = []
        self.external = []
        self.errors = []
        self.threads = []

    def on_apply(self, key, value):
        self.threads.append(threading.current_thread().name)
        self.applied.append((key, value))

    def on_timeout(self, key, value):
        self.timeouts.append((key, value))

    def on_external(self, key, value):
        self.external.append((key, value))

    def on_error(self, message):
        self.errors.append(message)


def setup(tmp_path, confirmers, ports=(INPUT, OUTPUT, "Keys"), device=True, timeout=1.0):
    rtmidi = FakeRtMidi(list(ports), list(ports))
    clock = FakeClock()
    driver = MidiCommunicationDriver(
        config_path=tmp_path / "midi.json",
        rtmidi_module=rtmidi,
        clock=clock,
        confirmation_timeout=timeout,
    )
    if device:
        driver.register_device(MidiDevice("Keys", DEV, rtmidi_module=rtmidi), channel=1)
    rec = Recorder()
    driver.set_callbacks(rec.on_apply, rec.on_timeout, rec.on_external, rec.on_error)
    driver.set_control_confirmers(lambda key: set(confirmers.get(key, ())))
    driver.start()
    return rtmidi, clock, driver, rec


def host_out(rtmidi):
    (out,) = rtmidi.outputs_opened_on(OUTPUT)
    return out


def dev_out(rtmidi):
    (out,) = rtmidi.outputs_opened_on("Keys")
    return out


def expire(driver, clock, seconds=1.5):
    clock.now += seconds
    driver._notify_timer()


def settle(driver):
    """Wait until everything queued on the input thread was processed."""
    marker = threading.Event()
    driver._post_callback(marker.set)
    assert marker.wait(2.0)


def test_coupler_applies_only_after_device_and_host_mirror(tmp_path):
    rtmidi, clock, driver, rec = setup(tmp_path, {COUPLER: {HOST, DEV}})
    try:
        driver.request_change(COUPLER, 1, 0)
        assert wait_for(lambda: [0x9B, 5, 100] in host_out(rtmidi).sent)
        assert [0x9B, 5, 100] in dev_out(rtmidi).sent
        rtmidi.fire_port(INPUT, [0x9B, 5, 100])
        settle(driver)
        assert rec.applied == []
        rtmidi.fire_port("Keys", [0x9B, 5, 100])
        assert wait_for(lambda: rec.applied == [(COUPLER, 1)])
        assert rec.threads == [driver.input_thread_name]
        assert rec.external == []
    finally:
        driver.stop()


def test_voice_applies_after_host_only(tmp_path):
    rtmidi, clock, driver, rec = setup(tmp_path, {VOICE: {HOST}})
    try:
        driver.request_change(VOICE, 1, 0)
        assert wait_for(lambda: [0x9D, 7, 100] in host_out(rtmidi).sent)
        assert dev_out(rtmidi).sent == []
        rtmidi.fire_port(INPUT, [0x9D, 7, 100])
        assert wait_for(lambda: rec.applied == [(VOICE, 1)])
    finally:
        driver.stop()


def test_change_without_confirmers_applies_immediately(tmp_path):
    rtmidi, clock, driver, rec = setup(tmp_path, {})
    try:
        driver.request_change(VOICE, 1, 0)
        assert wait_for(lambda: rec.applied == [(VOICE, 1)])
        assert host_out(rtmidi).sent == []
    finally:
        driver.stop()


def test_timeout_calls_on_timeout_and_state_not_applied(tmp_path):
    rtmidi, clock, driver, rec = setup(tmp_path, {VOICE: {HOST}})
    try:
        driver.request_change(VOICE, 1, 0)
        expire(driver, clock)
        assert wait_for(lambda: rec.timeouts == [(VOICE, 1)])
        assert rec.applied == []
    finally:
        driver.stop()


def test_timeout_sends_previous_value_to_endpoints_that_confirmed(tmp_path):
    rtmidi, clock, driver, rec = setup(tmp_path, {COUPLER: {HOST, DEV}})
    try:
        driver.request_change(COUPLER, 1, 0)
        rtmidi.fire_port(INPUT, [0x9B, 5, 100])
        settle(driver)
        expire(driver, clock)
        assert wait_for(lambda: [0x8B, 5, 0] in host_out(rtmidi).sent)
        assert rec.timeouts == [(COUPLER, 1)]
        assert [0x8B, 5, 0] not in dev_out(rtmidi).sent
        # The rollback echo from the host is expected, not an external change.
        rtmidi.fire_port(INPUT, [0x8B, 5, 127])
        settle(driver)
        assert rec.external == []
        assert rec.applied == []
    finally:
        driver.stop()


def test_external_host_change_calls_on_external_and_forwards_to_device(tmp_path):
    rtmidi, clock, driver, rec = setup(tmp_path, {COUPLER: {HOST, DEV}})
    try:
        rtmidi.fire_port(INPUT, [0x9B, 5, 64])
        assert wait_for(lambda: rec.external == [(COUPLER, 1)])
        assert wait_for(lambda: [0x9B, 5, 100] in dev_out(rtmidi).sent)
        assert [0x9B, 5, 100] not in host_out(rtmidi).sent
    finally:
        driver.stop()


def test_forward_echo_expires_via_timer_then_device_message_is_a_request(tmp_path):
    # Small timeout: the fake clock only advances; the timer's real wait is
    # (deadline - now) seconds, so it must be woken when the echo is registered.
    rtmidi, clock, driver, rec = setup(tmp_path, {COUPLER: {HOST, DEV}}, timeout=0.05)
    try:
        rtmidi.fire_port(INPUT, [0x9B, 5, 64])
        assert wait_for(lambda: rec.external == [(COUPLER, 1)])
        assert wait_for(lambda: [0x9B, 5, 100] in dev_out(rtmidi).sent)
        clock.now += 1.0  # echo from the device never arrives
        assert wait_for(lambda: driver._tracker.next_deadline() is None)
        rtmidi.fire_port("Keys", [0x9B, 5, 100])
        assert wait_for(lambda: [0x9B, 5, 100] in host_out(rtmidi).sent)
        assert rec.external == [(COUPLER, 1)]
    finally:
        driver.stop()


def test_send_virtual_message_reports_unavailable_output(tmp_path):
    rtmidi, clock, driver, rec = setup(tmp_path, {}, ports=(INPUT, "Keys"))
    try:
        reasons = []
        driver._send_virtual_message([0x90, 1, 1], reasons.append)
        assert reasons and "unavailable" in reasons[0]
    finally:
        driver.stop()


def test_send_virtual_message_reports_drop_when_closed_while_full(tmp_path):
    driver = MidiCommunicationDriver(
        config_path=tmp_path / "midi.json",
        rtmidi_module=FakeRtMidi([], []),
        output_queue_size=1,
    )
    driver._virtual_output_available = True  # not started: nobody drains
    driver._send_virtual_message([0x90, 1, 1])
    reasons = []
    sender = threading.Thread(
        target=driver._send_virtual_message, args=([0x90, 2, 1], reasons.append)
    )
    sender.start()
    assert wait_for(lambda: driver.output_overflow_count == 1)
    driver._virtual_output_available = False
    sender.join(2.0)
    assert reasons and "dropped" in reasons[0]


def test_disconnected_device_drops_out_and_pending_completes(tmp_path):
    rtmidi, clock, driver, rec = setup(tmp_path, {COUPLER: {HOST, DEV}, VOICE: {HOST}})
    try:
        driver.request_change(COUPLER, 1, 0)
        rtmidi.fire_port(INPUT, [0x9B, 5, 100])
        settle(driver)
        assert rec.applied == []
        driver._devices[DEV].disconnect()  # real disconnect, no drop_confirmer
        assert wait_for(lambda: rec.applied == [(COUPLER, 1)])
        # Host is never dropped.
        driver.request_change(VOICE, 1, 0)
        driver.drop_confirmer(HOST)
        settle(driver)
        assert rec.applied == [(COUPLER, 1)]
    finally:
        driver.stop()


def test_device_without_input_is_not_awaited(tmp_path):
    rtmidi, clock, driver, rec = setup(tmp_path, {COUPLER: {HOST, DEV}})
    try:
        driver._devices[DEV].disconnect_input()
        driver.request_change(COUPLER, 1, 0)
        assert wait_for(lambda: [0x9B, 5, 100] in dev_out(rtmidi).sent)
        rtmidi.fire_port(INPUT, [0x9B, 5, 100])
        assert wait_for(lambda: rec.applied == [(COUPLER, 1)])
    finally:
        driver.stop()


def test_late_mirror_after_timeout_does_not_apply(tmp_path):
    rtmidi, clock, driver, rec = setup(tmp_path, {VOICE: {HOST}})
    try:
        driver.request_change(VOICE, 1, 0)
        expire(driver, clock)
        assert wait_for(lambda: rec.timeouts == [(VOICE, 1)])
        rtmidi.fire_port(INPUT, [0x9D, 7, 100])
        settle(driver)
        assert rec.applied == []
        assert rec.external == []
    finally:
        driver.stop()


def test_note_off_mirror_does_not_confirm_note_on_request(tmp_path):
    rtmidi, clock, driver, rec = setup(tmp_path, {VOICE: {HOST}})
    try:
        driver.request_change(VOICE, 1, 0)
        rtmidi.fire_port(INPUT, [0x8D, 7, 127])
        assert wait_for(lambda: rec.external == [(VOICE, 0)])
        assert rec.applied == []
        rtmidi.fire_port(INPUT, [0x9D, 7, 1])  # velocity ignored
        assert wait_for(lambda: rec.applied == [(VOICE, 1)])
    finally:
        driver.stop()


def test_cc_burst_confirms_only_last_value(tmp_path):
    rtmidi, clock, driver, rec = setup(tmp_path, {SWELL: {HOST}})
    try:
        driver.request_change(SWELL, 10, 0)
        clock.now += 0.8
        driver.request_change(SWELL, 20, 10)
        clock.now += 0.8
        driver.request_change(SWELL, 30, 20)
        rtmidi.fire_port(INPUT, [0xB0, 7, 10])
        rtmidi.fire_port(INPUT, [0xB0, 7, 20])
        settle(driver)
        assert rec.applied == [] and rec.external == []
        # Timeout runs from the last request: 0.9 s later nothing expired.
        clock.now += 0.9
        driver._notify_timer()
        settle(driver)
        assert rec.timeouts == []
        rtmidi.fire_port(INPUT, [0xB0, 7, 30])
        assert wait_for(lambda: rec.applied == [(SWELL, 30)])
    finally:
        driver.stop()


def test_flush_controls_requests_each_item(tmp_path):
    rtmidi, clock, driver, rec = setup(tmp_path, {})
    try:
        driver.flush_controls([(VOICE, 1, 0), (SWELL, 5, None)])
        assert wait_for(lambda: rec.applied == [(VOICE, 1), (SWELL, 5)])
    finally:
        driver.stop()


@pytest.mark.skip(reason="Logging is commented out (# LOG:)")
def test_rollback_send_failure_is_logged_and_reported_via_on_error(tmp_path, caplog):
    rtmidi, clock, driver, rec = setup(tmp_path, {COUPLER: {HOST, DEV}})
    try:
        driver.request_change(COUPLER, 1, 0)
        # Device sends run on the output thread: let the On go out first.
        assert wait_for(lambda: [0x9B, 5, 100] in dev_out(rtmidi).sent)
        rtmidi.fire_port("Keys", [0x9B, 5, 100])
        settle(driver)

        def boom(message):
            raise OSError("cable pulled")

        dev_out(rtmidi).send_message = boom
        with caplog.at_level(logging.WARNING):
            expire(driver, clock)
            assert wait_for(lambda: rec.timeouts == [(COUPLER, 1)])
            assert wait_for(lambda: len(rec.errors) == 1)
        assert "rollback" in rec.errors[0].lower()
        assert any("rollback" in r.getMessage().lower() for r in caplog.records)
    finally:
        driver.stop()


def test_host_rollback_send_failure_reported_via_on_error(tmp_path):
    rtmidi, clock, driver, rec = setup(tmp_path, {COUPLER: {HOST, DEV}})
    try:
        driver.request_change(COUPLER, 1, 0)
        rtmidi.fire_port(INPUT, [0x9B, 5, 100])
        settle(driver)

        def boom(message):
            raise OSError("loopMIDI gone")

        host_out(rtmidi).send_message = boom
        expire(driver, clock)
        assert wait_for(lambda: rec.timeouts == [(COUPLER, 1)])
        assert wait_for(lambda: len(rec.errors) == 1)
        assert "rollback" in rec.errors[0].lower()
    finally:
        driver.stop()


def test_callback_exception_does_not_stop_engine(tmp_path):
    rtmidi, clock, driver, rec = setup(tmp_path, {VOICE: {HOST}})
    calls = []

    def bad_apply(key, value):
        calls.append(value)
        raise RuntimeError("ui broke")

    driver.set_callbacks(bad_apply, rec.on_timeout, rec.on_external, rec.on_error)
    try:
        driver.request_change(VOICE, 1, 0)
        rtmidi.fire_port(INPUT, [0x9D, 7, 100])
        assert wait_for(lambda: calls == [1])
        driver.request_change(VOICE, 0, 1)
        rtmidi.fire_port(INPUT, [0x8D, 7, 0])
        assert wait_for(lambda: calls == [1, 0])
        # Timer thread survives a failing callback too.
        failed_timeouts = []

        def bad_timeout(key, value):
            failed_timeouts.append(value)
            raise RuntimeError("callback failed")

        driver.set_callbacks(rec.on_apply, bad_timeout, rec.on_external, rec.on_error)
        driver.request_change(VOICE, 1, 0)
        expire(driver, clock)
        assert wait_for(lambda: failed_timeouts == [1])
        driver.set_callbacks(rec.on_apply, rec.on_timeout, rec.on_external, rec.on_error)
        driver.request_change(VOICE, 0, 1)
        expire(driver, clock)
        assert wait_for(lambda: rec.timeouts == [(VOICE, 0)])
        assert driver.running
    finally:
        driver.stop()


def test_change_needing_missing_port_fails_fast_via_on_error(tmp_path):
    rtmidi, clock, driver, rec = setup(
        tmp_path, {VOICE: {HOST}}, ports=(INPUT, "Keys")
    )
    try:
        driver.request_change(VOICE, 1, 0)
        assert wait_for(lambda: len(rec.errors) == 1)
        assert "ORGANizer-Output" in rec.errors[0]
        assert driver._tracker.next_deadline() is None
        assert rec.applied == [] and rec.timeouts == []
    finally:
        driver.stop()


def test_device_cc_without_pending_is_a_request_confirmed_by_host_and_device(
    tmp_path,
):
    rtmidi, clock, driver, rec = setup(tmp_path, {SWELL: {HOST, DEV}})
    try:
        rtmidi.fire_port("Keys", [0xB0, 7, 90])  # the pedal moves
        assert wait_for(lambda: [0xB0, 7, 90] in host_out(rtmidi).sent)
        settle(driver)
        # The requesting device is told last: nothing until the host agrees.
        assert [0xB0, 7, 90] not in dev_out(rtmidi).sent
        assert rec.applied == [] and rec.external == []

        # The device's own move counts as its confirmation: only the host
        # is awaited.
        rtmidi.fire_port(INPUT, [0xB0, 7, 90])
        assert wait_for(lambda: rec.applied == [(SWELL, 90)])
        assert wait_for(lambda: [0xB0, 7, 90] in dev_out(rtmidi).sent)
        rtmidi.fire_port("Keys", [0xB0, 7, 90])  # an echo is absorbed
        settle(driver)
        assert rec.applied == [(SWELL, 90)] and rec.external == []
    finally:
        driver.stop()


def test_device_note_press_is_a_request_confirmed_by_host_and_device(tmp_path):
    rtmidi, clock, driver, rec = setup(tmp_path, {COUPLER: {HOST, DEV}})
    try:
        rtmidi.fire_port("Keys", [0x9B, 5, 127])  # the button is pressed
        assert wait_for(lambda: [0x9B, 5, 100] in host_out(rtmidi).sent)
        settle(driver)
        assert [0x9B, 5, 100] not in dev_out(rtmidi).sent  # told last
        assert rec.applied == [] and rec.external == []

        # The press is the device's own confirmation: only the host is awaited.
        rtmidi.fire_port(INPUT, [0x9B, 5, 100])  # the host agrees
        assert wait_for(lambda: rec.applied == [(COUPLER, 1)])
        assert wait_for(lambda: [0x9B, 5, 100] in dev_out(rtmidi).sent)
        rtmidi.fire_port("Keys", [0x9B, 5, 100])  # an echo is absorbed
        settle(driver)
        assert rec.applied == [(COUPLER, 1)] and rec.external == []
    finally:
        driver.stop()


def test_device_note_press_rejected_by_host_reverts_the_device(tmp_path):
    rtmidi, clock, driver, rec = setup(tmp_path, {COUPLER: {HOST, DEV}})
    try:
        rtmidi.fire_port("Keys", [0x9B, 5, 127])
        assert wait_for(lambda: [0x9B, 5, 100] in host_out(rtmidi).sent)
        settle(driver)
        expire(driver, clock)  # the host never agrees
        assert wait_for(lambda: rec.timeouts == [(COUPLER, 1)])
        assert wait_for(lambda: [0x8B, 5, 0] in dev_out(rtmidi).sent)
        assert [0x9B, 5, 100] not in dev_out(rtmidi).sent
        assert rec.applied == []
    finally:
        driver.stop()


def test_device_sends_are_serialised_on_the_output_thread(tmp_path):
    rtmidi, clock, driver, rec = setup(tmp_path, {COUPLER: {HOST, DEV}})
    try:
        out = dev_out(rtmidi)
        seen = []
        original = out.send_message

        def recording(message):
            seen.append((threading.current_thread().name, list(message)))
            original(message)

        out.send_message = recording
        driver.request_change(COUPLER, 1, 0)
        driver.request_change(COUPLER, 0, 1)
        assert wait_for(lambda: len(seen) == 2)
        assert [name for name, _ in seen] == [driver.output_thread_name] * 2
        assert [message for _, message in seen] == [[0x9B, 5, 100], [0x8B, 5, 0]]
    finally:
        driver.stop()


def test_device_listeners_run_on_the_engine_input_thread(tmp_path):
    rtmidi, clock, driver, rec = setup(tmp_path, {})
    try:
        device = next(iter(driver.devices))
        threads = []
        device.add_message_listener(
            lambda message: threads.append(threading.current_thread().name)
        )
        rtmidi.fire_port("Keys", [0x90, 60, 100])
        assert wait_for(lambda: threads)
        assert threads == [driver.input_thread_name]
    finally:
        driver.stop()


def test_device_cc_applies_and_replies_when_host_is_not_awaited(tmp_path):
    rtmidi, clock, driver, rec = setup(tmp_path, {SWELL: {HOST, DEV}})
    driver.set_unawaited_confirmers(lambda key: {HOST})
    try:
        rtmidi.fire_port("Keys", [0xB0, 7, 33])
        assert wait_for(lambda: rec.applied == [(SWELL, 33)])
        assert wait_for(lambda: [0xB0, 7, 33] in host_out(rtmidi).sent)
        assert wait_for(lambda: [0xB0, 7, 33] in dev_out(rtmidi).sent)
    finally:
        driver.stop()


def test_swell_route_awaits_host_only_with_host_confirms():
    from organizer.models import OrganState, ControllerObject
    from organizer.services.midi_components.engine_adapter import build_routes

    state = OrganState()
    swell = ControllerObject("s1", "Swell", "dev", 11)
    state.swells.append(swell)
    for flag, expected in ((False, frozenset({"host"})), (True, frozenset())):
        swell.host_confirms = flag
        by_key, _, _ = build_routes(state, channel_for_device=lambda d: 1)
        (route,) = by_key.values()
        assert route.unawaited == expected


def test_device_cc_on_physical_channel_matches_its_logical_route(tmp_path):
    # The device is assigned logical channel 2 but sends on channel 1; the
    # route is keyed on the logical channel, and the reply goes out on the
    # device's physical channel.
    logical = ControlKey("cc", 2, 21)
    rtmidi, clock, driver, rec = setup(tmp_path, {logical: {HOST, DEV}}, device=False)
    driver.register_device(MidiDevice("Keys", DEV, rtmidi_module=rtmidi), channel=2)
    driver.set_unawaited_confirmers(lambda key: {HOST})
    try:
        rtmidi.fire_port("Keys", [0xB0, 21, 10])
        assert wait_for(lambda: rec.applied == [(logical, 10)])
        assert wait_for(lambda: [0xB1, 21, 10] in host_out(rtmidi).sent)
        assert wait_for(lambda: [0xB0, 21, 10] in dev_out(rtmidi).sent)
    finally:
        driver.stop()


def test_intercepted_device_press_is_not_sent_or_awaited(tmp_path):
    rtmidi, clock, driver, rec = setup(tmp_path, {COUPLER: {HOST, DEV}})
    seen = []
    driver.set_press_interceptor(
        lambda key, value, device: seen.append((key, value, device)) or True
    )
    try:
        rtmidi.fire_port("Keys", [0x9B, 5, 127])
        assert wait_for(lambda: seen == [(COUPLER, 1, DEV)])
        settle(driver)
        assert host_out(rtmidi).sent == []
        assert driver._tracker.next_deadline() is None
        assert rec.applied == [] and rec.timeouts == []
    finally:
        driver.stop()


def test_typed_assignments_add_no_device_confirmer(tmp_path):
    from organizer.models import MidiControlAssignment, midi_control_id
    from organizer.services.midi_components.engine_adapter import build_routes
    from organizer.services.organ_service import OrganService

    organ = OrganService(tmp_path / "organizer.json")
    keyboard = organ.add_keyboard("Great", "Manual", "great")
    voice = organ.add_voice(keyboard.object_id, "Principal")
    general = organ.create_general("Full")
    voice_id = midi_control_id("voice", voice.voice_id)
    general_id = midi_control_id("general", general.general_id)
    assignments = organ.state.midi_assignments
    assignments[voice_id] = MidiControlAssignment(
        voice.midi_channel, voice.midi_note, ["a"], host_confirms=True,
        type="momentary-program", input_channel=1, number=5)
    assignments[general_id] = MidiControlAssignment(
        None, None, ["a"], host_confirms=True,
        type="momentary-program", input_channel=1, number=6)
    _by_key, by_id, _ = build_routes(organ.state)
    assert by_id[voice_id].confirmers == {"host"}
    assert by_id[voice_id].unawaited == {"host"}
    assert general_id not in by_id

    assignments[general_id] = MidiControlAssignment(
        9, 40, ["a"], host_confirms=True,
        type="momentary-program", input_channel=1, number=6)
    _by_key, by_id, _ = build_routes(organ.state)
    assert by_id[general_id].confirmers == {"host"}
    assert by_id[general_id].unawaited == {"host"}
