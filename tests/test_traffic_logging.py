import logging

import pytest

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
