"""Codec for the message types a switch (button, piston, tab) can send and receive.

Unlike ``messages``, which carries the on/off protocol of the engine, this
reads note, CC, NRPN, program change and SysEx messages of consoles, and tells
what each means for a switch of a given type. CC and NRPN are on at value 127
and off at 0; other values are ignored.
"""
from __future__ import annotations

import time
from collections.abc import Callable, Hashable
from dataclasses import dataclass

from .constants import (
    CONTROL_CHANGE,
    NOTE_OFF,
    NOTE_ON,
    PROGRAM_CHANGE,
    STATUS_CHANNEL_MASK,
    STATUS_COMMAND_MASK,
    SYSTEM_STATUS,
)
from .messages import encode_cc, encode_note

SWITCH_TYPES: tuple[str, ...] = (
    "note",
    "cc",
    "nrpn",
    "momentary-note",
    "momentary-cc",
    "momentary-nrpn",
    "momentary-program",
    "momentary-sysex",
    "alternating-note",
    "alternating-cc",
    "toggle-program",
)
DEFAULT_TYPE = "note"

SYSEX_START = 0xF0
SYSEX_END = 0xF7
ON_VALUE = 127
OFF_VALUE = 0

NRPN_MSB_CC = 99
NRPN_LSB_CC = 98
RPN_CCS = (101, 100)
DATA_MSB_CC = 6
DATA_LSB_CC = 38


@dataclass(frozen=True)
class SwitchEvent:
    kind: str  # "note_on" | "note_off" | "cc" | "nrpn" | "program" | "sysex"
    channel: int | None  # 1-16; None for sysex
    number: int  # note, CC, NRPN 0..16383, program; 0 for sysex
    value: int = 0  # velocity / CC value / NRPN data MSB
    sysex: str = ""  # "f0 .. f7" bytes as lower-case hex pairs joined by spaces


class SwitchDecoder:
    """Decodes the messages of one device, assembling NRPNs per channel."""

    def __init__(self) -> None:
        # channel -> [CC 99 value, CC 98 value]; None until received.
        self._nrpn: dict[int, list[int | None]] = {}

    def feed(self, message: list[int]) -> SwitchEvent | None:
        if not message:
            return None
        status = message[0]
        if status == SYSEX_START:
            if message[-1] != SYSEX_END:
                return None
            return SwitchEvent("sysex", None, 0, sysex=bytes(message).hex(" "))
        if status >= SYSTEM_STATUS or len(message) < 2:
            return None
        command = status & STATUS_COMMAND_MASK
        channel = (status & STATUS_CHANNEL_MASK) + 1
        if command == PROGRAM_CHANGE:
            return SwitchEvent("program", channel, message[1])
        if len(message) < 3:
            return None
        number, value = message[1], message[2]
        if command == NOTE_ON:
            return SwitchEvent("note_on", channel, number, value)
        if command == NOTE_OFF:
            return SwitchEvent("note_off", channel, number, value)
        if command == CONTROL_CHANGE:
            return self._control_change(channel, number, value)
        return None

    def _control_change(self, channel: int, number: int, value: int) -> SwitchEvent | None:
        if number in (NRPN_MSB_CC, NRPN_LSB_CC):
            selection = self._nrpn.setdefault(channel, [None, None])
            selection[0 if number == NRPN_MSB_CC else 1] = value
            return None
        if number in RPN_CCS:
            # Data entry now belongs to the RPN, not to the earlier NRPN.
            self._nrpn.pop(channel, None)
        msb, lsb = self._nrpn.get(channel, (None, None))
        if msb is not None and lsb is not None:
            if number == DATA_MSB_CC:
                return SwitchEvent("nrpn", channel, msb * 128 + lsb, value)
            if number == DATA_LSB_CC:
                return None
        return SwitchEvent("cc", channel, number, value)


def _split(data: list[int]) -> list[list[int]]:
    """Cuts concatenated complete messages (no running status) apart."""
    messages = []
    start = 0
    while start < len(data):
        status = data[start]
        if status == SYSEX_START:
            end = data.index(SYSEX_END, start) + 1 if SYSEX_END in data[start:] else len(data)
        elif status & STATUS_COMMAND_MASK == PROGRAM_CHANGE:
            end = start + 2
        else:
            end = start + 3
        messages.append(data[start:end])
        start = end
    return messages


def decode_bytes(data: list[int]) -> SwitchEvent | None:
    """The first event of a whole sequence, e.g. a detected NRPN."""
    decoder = SwitchDecoder()
    for message in _split(data):
        event = decoder.feed(message)
        if event is not None:
            return event
    return None


def _level(event: SwitchEvent) -> str | None:
    if event.value == ON_VALUE:
        return "on"
    return "off" if event.value == OFF_VALUE else None


def interpret(
    switch_type: str,
    channel: int | None,
    number: int,
    sysex: str,
    event: SwitchEvent,
) -> str | None:
    """What ``event`` does to a switch: "on", "off", "toggle" or nothing."""
    if switch_type == "momentary-sysex":
        return "toggle" if event.kind == "sysex" and event.sysex == sysex else None
    if event.channel != channel or event.number != number:
        return None
    kind = event.kind
    if switch_type == "note":
        return {"note_on": "on", "note_off": "off"}.get(kind)
    if switch_type == "momentary-note":
        return "toggle" if kind == "note_on" and event.value > 0 else None
    if switch_type == "alternating-note":
        return "toggle" if kind in ("note_on", "note_off") else None
    if switch_type in ("momentary-program", "toggle-program"):
        return "toggle" if kind == "program" else None
    if switch_type in ("cc", "momentary-cc", "alternating-cc"):
        wanted = "cc"
    elif switch_type in ("nrpn", "momentary-nrpn"):
        wanted = "nrpn"
    else:
        return None
    level = _level(event) if kind == wanted else None
    if level is None:
        return None
    if switch_type.startswith("momentary-"):
        return "toggle" if level == "on" else None
    if switch_type.startswith("alternating-"):
        return "toggle"
    return level


def encode(kind: str, channel: int, number: int, on: bool) -> list[list[int]]:
    """Messages that show a switch state; ``kind`` is "note", "cc" or "nrpn"."""
    value = ON_VALUE if on else OFF_VALUE
    if kind == "note":
        message = encode_note(channel, number, on)
        if on:
            message[2] = ON_VALUE  # lamps: full velocity, unlike a key
        return [message]
    if kind == "cc":
        return [encode_cc(channel, number, value)]
    if kind == "nrpn":
        msb, lsb = divmod(number, 128)
        return [
            encode_cc(channel, NRPN_MSB_CC, msb),
            encode_cc(channel, NRPN_LSB_CC, lsb),
            encode_cc(channel, DATA_MSB_CC, value),
        ]
    raise ValueError(f"unknown output kind: {kind!r}")


def program_change(channel: int, number: int) -> list[int]:
    return [PROGRAM_CHANGE | (channel - 1), number]


class Debouncer:
    """Rejects a key repeated within ``window`` seconds (contact bounce)."""

    def __init__(self, clock: Callable[[], float] = time.monotonic, window: float = 0.1) -> None:
        self._clock = clock
        self._window = window
        self._accepted: dict[Hashable, float] = {}

    def accept(self, key: Hashable) -> bool:
        now = self._clock()
        last = self._accepted.get(key)
        if last is not None and now - last < self._window:
            return False
        self._accepted[key] = now
        return True
