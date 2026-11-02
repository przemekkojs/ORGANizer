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


def couple_message(driver: Any, device_id: str, message: list[int]) -> list[list[int]]:
    status = message[0]
    if not 0x80 <= status < 0xF0:
        return [message.copy()]
    command = status & STATUS_COMMAND_MASK
    if command not in (NOTE_ON, NOTE_OFF) or len(message) < 3:
        return [message.copy()]

    note = message[1]
    velocity = message[2]
    is_note_on = command == NOTE_ON and velocity > 0
    note_key = (device_id, status & STATUS_CHANNEL_MASK, note)
    if is_note_on:
        extra_notes = driver._coupled_notes(device_id, note)
        driver._active_notes[note_key].append(extra_notes)
    else:
        matching_notes = driver._active_notes.get(note_key)
        extra_notes = matching_notes.popleft() if matching_notes else []
        if matching_notes is not None and not matching_notes:
            driver._active_notes.pop(note_key, None)

    lower_notes = [value for value in extra_notes if value < note]
    higher_notes = [value for value in extra_notes if value > note]
    messages = []
    for transformed_note in lower_notes:
        transformed = message.copy()
        transformed[1] = transformed_note
        messages.append(transformed)
    messages.append(message.copy())
    for transformed_note in higher_notes:
        transformed = message.copy()
        transformed[1] = transformed_note
        messages.append(transformed)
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
    routes = [
        (output_id, octave_shift)
        for output_id, input_id, octave_shift in driver._channel_couplers or ()
        if input_id == device_id
    ]
    status = message[0]
    command = status & STATUS_COMMAND_MASK
    is_note = (
        0x80 <= status < 0xF0
        and command in (NOTE_ON, NOTE_OFF)
        and len(message) >= 3
    )
    is_note_on = is_note and command == NOTE_ON and message[2] > 0
    note_key = (device_id, status & STATUS_CHANNEL_MASK, message[1]) if is_note else None
    if not routes and (not is_note or is_note_on):
        return []

    if is_note_on:
        outputs = driver._channel_coupler_outputs(device_id, message[1], routes)
        driver._active_coupler_notes[note_key].append(outputs)
    elif is_note:
        matching_notes = driver._active_coupler_notes.get(note_key)
        outputs = matching_notes.popleft() if matching_notes else []
        if matching_notes is not None and not matching_notes:
            driver._active_coupler_notes.pop(note_key, None)
        if not outputs:
            if not routes:
                return []
            outputs = driver._channel_coupler_outputs(
                device_id, message[1], routes
            )
        if not outputs:
            return []
    else:
        outputs = [(device_id, 0)]
        seen_outputs = {device_id}
        for output_id, _ in routes:
            if output_id not in seen_outputs:
                outputs.append((output_id, 0))
                seen_outputs.add(output_id)

    result = []
    for output_id, note in outputs:
        routed_message = message.copy()
        if is_note:
            routed_message[1] = note
        output_channel = driver._channels[output_id] - 1
        if 0x80 <= status < 0xF0:
            routed_message[0] = command | output_channel
        result.append(routed_message)
    return result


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
