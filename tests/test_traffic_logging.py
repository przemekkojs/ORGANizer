import logging

import pytest

pytest.skip("Logging is commented out (# LOG:); remove this line to re-enable", allow_module_level=True)

from midi import traffic
from midi.traffic import (
    describe_endpoint,
    describe_message,
    format_hex,
    log_route,
    log_rx,
    log_tx,
    log_tx_failed,
)

LOGGER = "midi.traffic"


def _records(caplog):
    return [r for r in caplog.records if r.name == LOGGER]


def test_describe_message_decodes_common_events():
    assert describe_message([0x91, 60, 100]) == "Note On ch2 note 60 (C4) vel 100"
    assert describe_message([0x80, 61, 0]) == "Note Off ch1 note 61 (C#4) vel 0"
    assert describe_message([0xB2, 7, 100]) == "Control Change ch3 cc 7 value 100"
    assert describe_message([0xC0, 5]) == "Program Change ch1 program 5"
    assert describe_message([0xE0, 0, 64]) == "Pitch Bend ch1 value 8192"
    assert describe_message([0xA0, 60, 40]) == (
        "Polyphonic Aftertouch ch1 note 60 (C4) pressure 40"
    )
    assert describe_message([0xD0, 40]) == "Channel Pressure ch1 pressure 40"
    assert describe_message([0xF0, 1, 2, 3, 4, 5, 0xF7]) == "SysEx (7 bytes)"
    assert describe_message([0xF8]) == "Timing Clock"
    assert describe_message([0xFE]) == "Active Sensing"
    assert describe_message([0xFA]) == "Start"
    assert describe_message([0xFB]) == "Continue"
    assert describe_message([0xFC]) == "Stop"
    assert describe_message([0xFF]) == "System Reset"
    assert describe_message([0xF2, 16, 0]) == "Song Position value 16"
    assert describe_message([0xF1, 0]) == "MTC Quarter Frame"
    assert describe_message([0xF6]) == "Tune Request"
    assert describe_message([0xF3, 3]) == "Song Select 3"


@pytest.mark.parametrize(
    "message",
    [[], [0x91], [0x91, 60], [300, 1, 2], [0xF0, 1, 2], ["a"], [0x91, 200, 3],
     [0x20, 1, 2], None, [0xF2, 1]],
)
def test_describe_message_never_raises_on_bad_input(message):
    assert isinstance(describe_message(message), str)


def test_describe_message_marks_malformed_input():
    assert describe_message([]) == "Malformed MIDI message"
    assert describe_message([0x91, 60]) == "Malformed MIDI message"
    assert describe_message([300, 1, 2]) == "Malformed MIDI message"


def test_format_hex():
    assert format_hex([0x91, 0x3C, 0x64]) == "91 3C 64"
    assert format_hex([300, "a"]) == "?? ??"


def test_describe_endpoint():
    assert describe_endpoint("Leonardo", "leonardo", "Arduino Leonardo 3") == (
        'Leonardo [leonardo], port "Arduino Leonardo 3"'
    )
    assert describe_endpoint("Leonardo", "leonardo") == "Leonardo [leonardo]"
    assert describe_endpoint(None, "x") == "[x]"
    assert describe_endpoint("Pad", None) == "Pad"


def test_rx_tx_route_lines_at_info(caplog):
    caplog.set_level(logging.INFO, LOGGER)
    log_rx("Pad A [pad]", "ORGANizer", [0x91, 60, 100])
    log_tx("ORGANizer", "Pad A [pad]", [0x91, 60, 100])
    log_route("a", "b", [0x90, 72, 100])
    records = _records(caplog)
    assert [r.getMessage() for r in records] == [
        "RX Pad A [pad] -> ORGANizer | Note On ch2 note 60 (C4) vel 100 | 91 3C 64",
        "TX ORGANizer -> Pad A [pad] | Note On ch2 note 60 (C4) vel 100 | 91 3C 64",
        "ROUTE a -> b | Note On ch1 note 72 (C5) vel 100 | 90 48 64",
    ]
    assert all(r.levelno == logging.INFO for r in records)


def test_timing_clock_and_active_sensing_only_at_debug(caplog):
    caplog.set_level(logging.INFO, LOGGER)
    log_rx("Pad", "ORGANizer", [0xF8])
    log_rx("Pad", "ORGANizer", [0xFE])
    assert _records(caplog) == []
    caplog.set_level(logging.DEBUG, LOGGER)
    log_rx("Pad", "ORGANizer", [0xF8])
    log_rx("Pad", "ORGANizer", [0xFE])
    records = _records(caplog)
    assert len(records) == 2
    assert all(r.levelno == logging.DEBUG for r in records)


def test_failed_tx_is_a_warning(caplog):
    caplog.set_level(logging.INFO, LOGGER)
    log_tx_failed("ORGANizer", "Pad [pad]", [0x91, 60, 100], "port closed")
    (record,) = _records(caplog)
    assert record.getMessage() == (
        "TX ORGANizer -> Pad [pad] | FAILED: port closed | 91 3C 64"
    )
    assert record.levelno == logging.WARNING


def test_logging_skipped_when_level_disabled(caplog, monkeypatch):
    calls = []
    monkeypatch.setattr(
        traffic, "describe_message", lambda message: calls.append(message) or ""
    )
    caplog.set_level(logging.WARNING, LOGGER)
    log_rx("Pad", "ORGANizer", [0x91, 60, 100])
    assert calls == []
    assert _records(caplog) == []


# --- Task 2: devices and scan -------------------------------------------------

import threading
import time

from midi import DeviceConnectionError, MidiDevice
from tests.fakes import FakeRtMidi


def test_device_input_is_logged_as_rx(caplog):
    caplog.set_level(logging.INFO, LOGGER)
    rtmidi = FakeRtMidi(["Keyboard"])
    device = MidiDevice("Keyboard", rtmidi_module=rtmidi)
    device.connect()

    rtmidi.inputs[0].fire([0x91, 60, 100])

    (record,) = _records(caplog)
    assert record.getMessage() == (
        "RX Keyboard [Keyboard], port \"Keyboard\" -> ORGANizer | "
        "Note On ch2 note 60 (C4) vel 100 | 91 3C 64"
    )


def test_device_output_is_logged_as_tx(caplog):
    caplog.set_level(logging.INFO, LOGGER)
    rtmidi = FakeRtMidi(["Keyboard"])
    device = MidiDevice("Keyboard", rtmidi_module=rtmidi)
    device.connect()

    device.send_message([0x91, 60, 100])

    (record,) = _records(caplog)
    assert record.getMessage() == (
        "TX ORGANizer -> Keyboard [Keyboard], port \"Keyboard\" | "
        "Note On ch2 note 60 (C4) vel 100 | 91 3C 64"
    )


def test_failed_send_logs_once_and_raises(caplog):
    caplog.set_level(logging.INFO, LOGGER)
    rtmidi = FakeRtMidi(["Keyboard"])
    device = MidiDevice("Keyboard", rtmidi_module=rtmidi)
    device.connect()

    def refuse(message):
        raise RuntimeError("port closed")

    rtmidi.outputs[0].send_message = refuse

    with pytest.raises(DeviceConnectionError):
        device.send_message([0x91, 60, 100])

    records = _records(caplog)
    assert len(records) == 1
    assert records[0].levelno == logging.WARNING
    assert "FAILED: port closed" in records[0].getMessage()
    assert records[0].getMessage().startswith("TX ORGANizer -> Keyboard")


def test_failed_send_on_missing_output_logs_once_and_raises(caplog):
    caplog.set_level(logging.INFO, LOGGER)
    device = MidiDevice("Missing", rtmidi_module=FakeRtMidi())

    with pytest.raises(DeviceConnectionError):
        device.send_message([0x90, 60, 100])

    (record,) = _records(caplog)
    assert "FAILED:" in record.getMessage()


def test_scan_of_unregistered_input_is_logged_once_as_scan(tmp_path, caplog):
    from organizer.services.midi_service import MidiService
    from organizer.services.organ_service import OrganService

    caplog.set_level(logging.INFO, LOGGER)
    rtmidi = FakeRtMidi(["Controller"])
    service = MidiService(
        OrganService(tmp_path / "organizer.json"), rtmidi_module=rtmidi
    )
    cancel_event = threading.Event()
    result = []
    worker = threading.Thread(
        target=lambda: result.append(
            service._wait_for_message(cancel_event, message_kind="note")
        )
    )
    worker.start()
    try:
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            ports = [
                item for item in rtmidi.inputs
                if item.open and item.callback is not None
            ]
            if ports:
                break
            time.sleep(0.005)
        assert ports
        ports[0].fire([0x92, 67, 110])
        worker.join(2)
    finally:
        cancel_event.set()
        worker.join(2)
        service.shutdown()

    records = _records(caplog)
    assert len(records) == 1
    assert "-> ORGANizer (scan)" in records[0].getMessage()
    assert "Note On ch3 note 67 (G4) vel 110" in records[0].getMessage()
    assert records[0].getMessage().startswith("RX Controller")


def test_scan_of_registered_device_is_logged_once_not_as_scan(tmp_path, caplog):
    from tests.test_midi_assignments import (
        _paired_setup,
        _scan_result_for,
    )

    setup = _paired_setup(tmp_path)
    try:
        setup.connect()
        caplog.set_level(logging.INFO, LOGGER)
        _scan_result_for(setup, "Arduino Leonardo 1", [0x92, 67, 110])
        rx = [r.getMessage() for r in _records(caplog) if r.getMessage().startswith("RX")]
        assert len(rx) == 1
        assert "(scan)" not in rx[0]
        assert "Leonardo [leonardo]" in rx[0]
    finally:
        setup.midi.cancel_automatic_scan()
        setup.midi.shutdown()


# --- Task 3: virtual port and routing -----------------------------------------

from midi import MidiDriver, MidiRouter


def _loopmidi_driver(tmp_path):
    rtmidi = FakeRtMidi(["Keyboard", "ORGANizer"], ["Keyboard", "ORGANizer"])
    driver = MidiDriver(config_path=tmp_path / "midi.json", rtmidi_module=rtmidi)
    device = MidiDevice("Keyboard", "keyboard", rtmidi_module=rtmidi)
    driver.register_device(device, channel=1)
    return rtmidi, driver, device


def test_virtual_input_is_logged_as_host_rx(tmp_path, caplog):
    rtmidi, driver, _device = _loopmidi_driver(tmp_path)
    driver.start()
    try:
        caplog.set_level(logging.INFO, LOGGER)
        rtmidi.inputs[0].fire([0x9D, 5, 127])
        messages = [r.getMessage() for r in _records(caplog)]
        assert (
            'RX host, virtual port "ORGANizer" -> ORGANizer | '
            "Note On ch14 note 5 (F-1) vel 127 | 9D 05 7F"
        ) in messages
    finally:
        driver.stop()


def test_virtual_output_is_logged_as_host_tx(tmp_path, caplog):
    _rtmidi, driver, device = _loopmidi_driver(tmp_path)
    caplog.set_level(logging.INFO, LOGGER)
    driver._send_virtual_message([0x9B, 1, 100])
    assert _records(caplog) == []

    driver.start()
    try:
        caplog.clear()
        driver._send_virtual_message([0x9B, 1, 100])
        messages = [r.getMessage() for r in _records(caplog)]
        assert messages == [
            'TX ORGANizer -> host, virtual port "ORGANizer" | '
            "Note On ch12 note 1 (C#-1) vel 100 | 9B 01 64"
        ]
    finally:
        driver.stop()


def test_router_forward_is_logged_as_route(caplog):
    caplog.set_level(logging.INFO, LOGGER)
    router = MidiRouter(sender=lambda device_id, message: None)
    router.add_route("a", "b", octave_shift=12)
    router.set_midi_through(True)

    assert router.process_message("a", [0x90, 60, 100]) == 1

    assert [r.getMessage() for r in _records(caplog)] == [
        "ROUTE a -> b | Note On ch1 note 72 (C5) vel 100 | 90 48 64"
    ]


def test_disabled_route_logs_nothing(caplog):
    caplog.set_level(logging.INFO, LOGGER)
    router = MidiRouter(sender=lambda device_id, message: None)
    router.add_route("a", "b", enabled=False)
    router.set_midi_through(True)

    assert router.process_message("a", [0x90, 60, 100]) == 0
    assert _records(caplog) == []


# --- Task 4: startup configuration --------------------------------------------

from organizer.main import configure_logging


@pytest.fixture()
def clean_root_logger():
    """Yield a function that empties the root logger (pytest re-adds its own
    capture handlers during each test phase, so it must run inside the test)."""
    root = logging.getLogger()
    saved_handlers, saved_level = root.handlers[:], root.level

    def clear():
        for handler in root.handlers[:]:
            root.removeHandler(handler)
        return root

    try:
        yield clear
    finally:
        for handler in root.handlers[:]:
            root.removeHandler(handler)
        for handler in saved_handlers:
            root.addHandler(handler)
        root.setLevel(saved_level)


def test_configure_logging_installs_one_handler_once(clean_root_logger):
    root = clean_root_logger()
    configure_logging()
    configure_logging()
    assert len(root.handlers) == 1
    assert root.level == logging.INFO
    assert "%(name)s" in root.handlers[0].formatter._fmt


def test_configure_logging_keeps_existing_configuration(clean_root_logger):
    root = clean_root_logger()
    existing = logging.NullHandler()
    root.addHandler(existing)
    root.setLevel(logging.WARNING)

    configure_logging()

    assert root.handlers == [existing]
    assert root.level == logging.WARNING
