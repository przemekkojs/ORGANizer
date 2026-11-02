"""MIDI message codec with absolute note semantics.

Note Off always means off and Note On always means on; velocity is ignored
(Note On velocity 0 is still "on").
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .constants import (
    CONTROL_CHANGE,
    NOTE_OFF,
    NOTE_ON,
    STATUS_CHANNEL_MASK,
    STATUS_COMMAND_MASK,
    SYSTEM_STATUS,
)

NOTE_ON_VELOCITY = 100
NOTE_OFF_VELOCITY = 0


@dataclass(frozen=True)
class ControlKey:
    kind: str  # "note" or "cc"
    channel: int  # 1-16 logical
    number: int  # note or CC number


def encode_note(channel: int, note: int, enabled: bool) -> list[int]:
    if enabled:
        return [NOTE_ON | (channel - 1), note, NOTE_ON_VELOCITY]
    return [NOTE_OFF | (channel - 1), note, NOTE_OFF_VELOCITY]


def encode_cc(channel: int, cc: int, value: int) -> list[int]:
    return [CONTROL_CHANGE | (channel - 1), cc, value]


def decode(message: Sequence[int]) -> tuple[ControlKey, int] | None:
    if len(message) < 3:
        return None
    status = message[0]
    if status >= SYSTEM_STATUS:
        return None
    command = status & STATUS_COMMAND_MASK
    channel = (status & STATUS_CHANNEL_MASK) + 1
    if command == NOTE_ON:
        return ControlKey("note", channel, message[1]), 1
    if command == NOTE_OFF:
        return ControlKey("note", channel, message[1]), 0
    if command == CONTROL_CHANGE:
        return ControlKey("cc", channel, message[1]), message[2]
    return None
