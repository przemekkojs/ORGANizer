"""Accompaniment keys: notes an accompanist adds to the keys of one keyboard
channel. They are held like pressed keys, so couplers, the transposer and hold
counting treat them as the organist's own."""

from __future__ import annotations

from typing import Any

from midi.constants import (
    MAX_MIDI_NOTE,
    MIN_MIDI_NOTE,
    NOTE_OFF,
    NOTE_ON,
    RESERVED_LOGICAL_CHANNELS,
)

# The pseudo device of the accompaniment's presses: (KEY, channel, note).
KEY = "\0harmony"


def _ask(driver: Any, note: int | None, on: bool) -> Any:
    try:
        return driver._accompanist(note, on)
    except Exception:  # noqa: BLE001 - the melody must survive; LOG: placeholder
        return None


def follow(driver: Any, note: int, on: bool, velocity: int) -> list[list[int]]:
    """A key of the accompanist's channel moved; the caller holds the lock."""
    wanted = _ask(driver, note, on)
    return [] if wanted is None else apply(driver, wanted, velocity)


def apply(driver: Any, wanted: Any, velocity: int) -> list[list[int]]:
    """Make the accompaniment hold exactly the ``wanted`` (channel, note)."""
    from midi.couplers import _held_outputs

    wanted = {
        (channel, note) for channel, note in wanted
        if MIN_MIDI_NOTE <= note <= MAX_MIDI_NOTE
        and channel not in RESERVED_LOGICAL_CHANNELS
    }
    held = {(key[1], key[2]) for key in driver._note_holds.held_keys()
            if key[0] == KEY}
    messages = []
    for channel, note in sorted(held - wanted):
        released = driver._note_holds.release((KEY, channel, note))
        if released is not None:
            messages.extend(
                [NOTE_OFF | (output[0] - 1), output[1], 0] for output in released[1])
    for channel, note in sorted(wanted - held):
        key = (KEY, channel, note)
        started = driver._note_holds.press(key, velocity, _held_outputs(driver, key))
        messages.extend(
            [NOTE_ON | (output[0] - 1), output[1], velocity] for output in started)
    return messages


def drop(driver: Any) -> list[list[int]]:
    """Every solo key is gone: release all and tell the accompanist."""
    if driver._accompanist is None:
        return []
    _ask(driver, None, False)
    return apply(driver, (), 0)
