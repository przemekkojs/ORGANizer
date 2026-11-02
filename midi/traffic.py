import logging
from collections.abc import Sequence

logger = logging.getLogger("midi.traffic")

_MALFORMED = "Malformed MIDI message"
_NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
_SYSTEM_NAMES = {
    0xF1: "MTC Quarter Frame",
    0xF6: "Tune Request",
    0xF8: "Timing Clock",
    0xFA: "Start",
    0xFB: "Continue",
    0xFC: "Stop",
    0xFE: "Active Sensing",
    0xFF: "System Reset",
}
_QUIET_STATUSES = (0xF8, 0xFE)


def _note_name(note: int) -> str:
    return f"{_NOTE_NAMES[note % 12]}{note // 12 - 1}"


def describe_message(message: Sequence[int] | None) -> str:
    """Human-readable event for a raw MIDI message; never raises."""
    try:
        return _describe(message)
    except Exception:
        return _MALFORMED


def _describe(message: Sequence[int] | None) -> str:
    if not message:
        return _MALFORMED
    status = message[0]
    if not isinstance(status, int) or isinstance(status, bool):
        return _MALFORMED
    if not 0x80 <= status <= 0xFF:
        return _MALFORMED
    if status == 0xF0:
        return f"SysEx ({len(message)} bytes)"
    if status in _SYSTEM_NAMES:
        return _SYSTEM_NAMES[status]
    if status == 0xF2:
        data = _data(message, 2)
        return _MALFORMED if data is None else (
            f"Song Position value {data[0] | data[1] << 7}"
        )
    if status == 0xF3:
        data = _data(message, 1)
        return _MALFORMED if data is None else f"Song Select {data[0]}"
    if status >= 0xF0:
        return f"Undefined system message 0x{status:02X}"

    channel = (status & 0x0F) + 1
    command = status & 0xF0
    data = _data(message, 1 if command in (0xC0, 0xD0) else 2)
    if data is None:
        return _MALFORMED
    if command == 0x90:
        return (
            f"Note On ch{channel} note {data[0]} ({_note_name(data[0])}) "
            f"vel {data[1]}"
        )
    if command == 0x80:
        return (
            f"Note Off ch{channel} note {data[0]} ({_note_name(data[0])}) "
            f"vel {data[1]}"
        )
    if command == 0xA0:
        return (
            f"Polyphonic Aftertouch ch{channel} note {data[0]} "
            f"({_note_name(data[0])}) pressure {data[1]}"
        )
    if command == 0xB0:
        return f"Control Change ch{channel} cc {data[0]} value {data[1]}"
    if command == 0xC0:
        return f"Program Change ch{channel} program {data[0]}"
    if command == 0xD0:
        return f"Channel Pressure ch{channel} pressure {data[0]}"
    return f"Pitch Bend ch{channel} value {data[0] | data[1] << 7}"


def _data(message: Sequence[int], count: int) -> Sequence[int] | None:
    data = message[1 : 1 + count]
    if len(data) < count:
        return None
    if any(
        not isinstance(value, int) or isinstance(value, bool)
        or not 0 <= value <= 127
        for value in data
    ):
        return None
    return data


def format_hex(message: Sequence[int] | None) -> str:
    try:
        return " ".join(
            f"{value:02X}"
            if isinstance(value, int)
            and not isinstance(value, bool)
            and 0 <= value <= 255
            else "??"
            for value in message or ()
        )
    except Exception:
        return "??"


def describe_endpoint(
    name: str | None, device_id: str | None, port: str | None = None
) -> str:
    parts = []
    if name:
        parts.append(name)
    if device_id:
        parts.append(f"[{device_id}]")
    text = " ".join(parts)
    if port:
        text += f', port "{port}"'
    return text


def _level_for(message: Sequence[int] | None) -> int:
    try:
        if message and message[0] in _QUIET_STATUSES:
            return logging.DEBUG
    except Exception:
        pass
    return logging.INFO


def _emit(
    direction: str,
    source: str,
    target: str,
    message: Sequence[int] | None,
) -> None:
    level = _level_for(message)
    if not logger.isEnabledFor(level):
        return
    try:
        logger.log(
            level,
            "%s %s -> %s | %s | %s",
            direction,
            source,
            target,
            describe_message(message),
            format_hex(message),
        )
    except Exception:
        pass


def log_rx(source: str, target: str, message: Sequence[int]) -> None:
    _emit("RX", source, target, message)


def log_tx(source: str, target: str, message: Sequence[int]) -> None:
    _emit("TX", source, target, message)


def log_route(source: str, target: str, message: Sequence[int]) -> None:
    _emit("ROUTE", source, target, message)


def log_tx_failed(
    source: str, target: str, message: Sequence[int], reason: str
) -> None:
    if not logger.isEnabledFor(logging.WARNING):
        return
    try:
        logger.warning(
            "TX %s -> %s | FAILED: %s | %s",
            source,
            target,
            reason,
            format_hex(message),
        )
    except Exception:
        pass
