"""Sostenuto: released keys of a keyboard keep sounding until the next group.

A group runs from the first key pressed until no key of the keyboard is
physically down. Just before a key is released, a "held" press takes over its
note in the hold tracker, so the note never stops and couplers, the transposer
and re-targeting treat it like any pressed key. The next group's first key
releases the held presses.
"""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from midi.constants import NOTE_OFF

HELD = "\0sostenuto"  # the "device" of a held press: (HELD, channel, note)


def note_off(output: tuple[int, int]) -> list[int]:
    channel, note = output
    return [NOTE_OFF | (channel - 1), note, 0]


def release_holds(driver: Any, channels: Iterable[int]) -> list[tuple[int, int]]:
    """Drop the held presses of ``channels``; return the outputs that stopped.
    The caller holds the driver lock."""
    channels = set(channels)
    stopped: list[tuple[int, int]] = []
    for key in driver._note_holds.held_keys():
        if key[0] != HELD or key[1] not in channels:
            continue
        while (released := driver._note_holds.release(key)) is not None:
            stopped.extend(released[1])
    return stopped


def before_press(driver: Any, channels: Iterable[int]) -> list[list[int]]:
    """A key is pressed on ``channels``: where it starts a new group on a
    sostenuto keyboard, the previous group ends."""
    from midi.couplers import _key_notes

    starting = set(channels) & driver._sostenuto
    for key in driver._note_holds.held_keys():
        if key[0] != HELD:
            starting -= {channel for channel, _ in _key_notes(driver, key)}
    return [note_off(o) for o in release_holds(driver, starting)]


def before_release(
    driver: Any, notes: list[tuple[int, int]], velocity: int
) -> list[tuple[int, int]]:
    """Hold the (channel, note) pairs of a key about to be released; return
    the outputs that just started (none, unless the routes changed)."""
    from midi.couplers import _held_outputs

    started: list[tuple[int, int]] = []
    held = set(driver._note_holds.held_keys())
    for channel, note in notes:
        key = (HELD, channel, note)
        if channel in driver._sostenuto and key not in held:
            started.extend(driver._note_holds.press(
                key, velocity, _held_outputs(driver, key)))
    return started


def set_sostenuto(driver: Any, channels: Iterable[int]) -> None:
    """Replace the set of sostenuto keyboards (logical channels 1..16)."""
    from midi.couplers import retarget_held_notes

    wanted = set(channels)
    with driver._lock:
        for channel in wanted:
            driver._validate_channel(channel)
        removed = driver._sostenuto - wanted
        driver._sostenuto = wanted
        pending = [note_off(o) for o in release_holds(driver, removed)]
        if pending and driver._edge_couplers:
            pending.extend(retarget_held_notes(driver))
        driver._collect_unison()
    for message in pending:
        driver._send_keyboard_message(message)
    driver._flush_unison()
