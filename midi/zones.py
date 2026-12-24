"""Input zones: which logical channels a physical note goes to.

A device without zones plays its own logical channel. A device with zones
plays the targets of the zones a note matches, and nothing otherwise.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from midi.constants import (
    MAX_MIDI_NOTE,
    MIDI_CHANNELS,
    MIN_MIDI_NOTE,
    STATUS_CHANNEL_MASK,
)


@dataclass(frozen=True)
class InputZone:
    device_id: str
    channel: int | None  # 1-16; None = any
    low: int  # lowest and highest physical key, inclusive
    high: int
    transpose: int  # semitones
    target: int  # logical channel 1-16

    def __post_init__(self) -> None:
        if not 1 <= self.target <= MIDI_CHANNELS:
            raise ValueError("Zone target must be a logical channel 1-16")
        if self.channel is not None and not 1 <= self.channel <= MIDI_CHANNELS:
            raise ValueError("Zone channel must be 1-16 or None")
        if not MIN_MIDI_NOTE <= self.low <= self.high <= MAX_MIDI_NOTE:
            raise ValueError("Zone keys must satisfy 0 <= low <= high <= 127")


def targets(
    zones: Iterable[InputZone], device_id: str, message: list[int]
) -> list[tuple[int, int]]:
    """``(target channel, note)`` of a note message, without duplicates.

    A transposed note outside 0..127 is dropped.
    """
    channel = (message[0] & STATUS_CHANNEL_MASK) + 1
    key = message[1]
    result: dict[tuple[int, int], None] = {}
    for zone in zones:
        if zone.device_id != device_id or zone.channel not in (None, channel):
            continue
        note = key + zone.transpose
        if zone.low <= key <= zone.high and MIN_MIDI_NOTE <= note <= MAX_MIDI_NOTE:
            result[(zone.target, note)] = None
    return list(result)
