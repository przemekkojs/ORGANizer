from collections.abc import Iterable
from typing import Any

from midi.constants import (
    MAX_MIDI_NOTE,
    MIN_MIDI_NOTE,
    NOTE_OFF,
    NOTE_ON,
    STATUS_CHANNEL_MASK,
    STATUS_COMMAND_MASK,
)
from midi.device import MidiDevice


def set_couple_up(driver: Any, device: MidiDevice | str, enabled: bool) -> None:
    driver._set_coupling(device, "up", enabled)


def set_couple_down(driver: Any, device: MidiDevice | str, enabled: bool) -> None:
    driver._set_coupling(device, "down", enabled)


def set_channel_couplers(
    driver: Any, couplers: Iterable[tuple[str, str, int]]
) -> None:
    """Set virtual routes as (output device, input device, semitone shift)."""
    normalized: list[tuple[str, str, int]] = []
    seen: set[tuple[str, str, int]] = set()
    with driver._lock:
        for output_id, input_id, octave_shift in couplers:
            driver._require_device(output_id)
            driver._require_device(input_id)
            if (
                not isinstance(octave_shift, int)
                or isinstance(octave_shift, bool)
                or not -MAX_MIDI_NOTE <= octave_shift <= MAX_MIDI_NOTE
            ):
                raise ValueError("Coupler octave shift must be between -127 and 127")
            route = (output_id, input_id, octave_shift)
            if route not in seen:
                normalized.append(route)
                seen.add(route)
        driver._channel_couplers = normalized
        pending = retarget_held_notes(driver)
    for message in pending:
        driver._send_keyboard_message(message)


def _held_outputs(driver: Any, key: tuple[str, int, int]) -> list[tuple[str, int]]:
    """Output notes a held key should currently sound, own note included."""
    device_id, _, note = key
    if driver._channel_couplers is None:
        notes = sorted({note, *driver._coupled_notes(device_id, note)})
        return [(device_id, value) for value in notes]
    routes = _routes_for(driver, device_id)
    if not routes:
        return []
    return driver._channel_coupler_outputs(device_id, note, routes)


def _routes_for(driver: Any, device_id: str) -> list[tuple[str, int]]:
    return [
        (output_id, octave_shift)
        for output_id, input_id, octave_shift in driver._channel_couplers or ()
        if input_id == device_id
    ]


def _note_message(
    driver: Any,
    key: tuple[str, int, int],
    output: tuple[str, int],
    command: int,
    velocity: int,
) -> list[int]:
    device_id, channel, _ = key
    output_id, note = output
    if driver._channel_couplers is None:
        return driver._map_to_logical(device_id, [command | channel, note, velocity])
    return [command | (driver._channels[output_id] - 1), note, velocity]


def couple_message(driver: Any, device_id: str, message: list[int]) -> list[list[int]]:
    """Virtual messages for a device message, with held notes counted."""
    status = message[0]
    command = status & STATUS_COMMAND_MASK
    is_note = (
        0x80 <= status < 0xF0
        and command in (NOTE_ON, NOTE_OFF)
        and len(message) >= 3
    )
    if not is_note:
        return _plain_messages(driver, device_id, message)

    key = (device_id, status & STATUS_CHANNEL_MASK, message[1])
    velocity = message[2]
    if command == NOTE_ON and velocity > 0:
        started = driver._note_holds.press(
            key, velocity, _held_outputs(driver, key)
        )
        return [
            _note_message(driver, key, output, NOTE_ON, velocity)
            for output in started
        ]

    released = driver._note_holds.release(key)
    if released is not None:
        _, stopped = released
    else:  # Note Off for a key we never saw pressed
        stopped = _held_outputs(driver, key)
    return [
        _note_message(driver, key, output, command, velocity) for output in stopped
    ]


def _plain_messages(
    driver: Any, device_id: str, message: list[int]
) -> list[list[int]]:
    status = message[0]
    if driver._channel_couplers is None:
        return [driver._map_to_logical(device_id, message.copy())]
    routes = _routes_for(driver, device_id)
    if not routes:
        return []
    outputs = [device_id]
    for output_id, _ in routes:
        if output_id not in outputs:
            outputs.append(output_id)
    result = []
    for output_id in outputs:
        routed = message.copy()
        if 0x80 <= status < 0xF0:
            routed[0] = (status & STATUS_COMMAND_MASK) | (
                driver._channels[output_id] - 1
            )
        result.append(routed)
    return result


def retarget_held_notes(driver: Any) -> list[list[int]]:
    """Messages for held keys after couplers changed; caller holds the lock."""
    stopped, started = driver._note_holds.retarget(
        lambda key: _held_outputs(driver, key)
    )
    messages = []
    for key, _, outputs in stopped:
        messages.extend(_note_message(driver, key, o, NOTE_OFF, 0) for o in outputs)
    for key, press, outputs in started:
        messages.extend(
            _note_message(driver, key, o, NOTE_ON, press.velocity) for o in outputs
        )
    return messages


def coupled_notes(driver: Any, device_id: str, note: int) -> list[int]:
    transformed: list[int] = []
    if driver._couple_down.get(device_id, False):
        lower = note - driver.octave_interval
        if MIN_MIDI_NOTE <= lower <= MAX_MIDI_NOTE and lower != note:
            transformed.append(lower)
    if driver._couple_up.get(device_id, False):
        higher = note + driver.octave_interval
        if MIN_MIDI_NOTE <= higher <= MAX_MIDI_NOTE and higher != note:
            transformed.append(higher)
    return transformed


def channel_couple_messages(
    driver: Any, device_id: str, message: list[int]
) -> list[list[int]]:
    return couple_message(driver, device_id, message)


def channel_coupler_outputs(
    driver: Any,
    input_id: str,
    note: int,
    routes: list[tuple[str, int]],
) -> list[tuple[str, int]]:
    outputs = [(input_id, note)]
    seen = set(outputs)
    for output_id, octave_shift in routes:
        shifted_note = note + octave_shift
        if not MIN_MIDI_NOTE <= shifted_note <= MAX_MIDI_NOTE:
            continue
        output = (output_id, shifted_note)
        if output not in seen:
            outputs.append(output)
            seen.add(output)
    return outputs


def set_coupling(
    driver: Any, device: MidiDevice | str, direction: str, enabled: bool
) -> None:
    with driver._lock:
        device_id = driver._require_device(device)
        target = driver._couple_up if direction == "up" else driver._couple_down
        enabled = bool(enabled)
        if target.get(device_id, False) == enabled:
            return
        target[device_id] = enabled
        driver._preferences[device_id][f"couple_{direction}"] = enabled
        driver._save_configuration()
        pending = retarget_held_notes(driver) if driver._channel_couplers is None else []
    for message in pending:
        driver._send_keyboard_message(message)
