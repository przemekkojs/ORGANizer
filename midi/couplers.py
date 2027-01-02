from collections.abc import Iterable, Mapping
from typing import Any

from midi.constants import (
    MAX_MIDI_NOTE,
    MIN_MIDI_NOTE,
    NOTE_OFF,
    NOTE_ON,
    RESERVED_LOGICAL_CHANNELS,
    STATUS_CHANNEL_MASK,
    STATUS_COMMAND_MASK,
)
from midi.device import MidiDevice
from midi.keyboard_options import KeyOptions, map_key
from midi import accompaniment, sostenuto
from midi.zones import InputZone, targets as zone_targets


MAX_TRANSPOSE = 11
VIRTUAL = "\0virtual"  # the "device" of on-screen keys: (VIRTUAL, channel-1, note)
_VIRTUAL_VELOCITY = 100


def set_couple_up(driver: Any, device: MidiDevice | str, enabled: bool) -> None:
    driver._set_coupling(device, "up", enabled)


def set_couple_down(driver: Any, device: MidiDevice | str, enabled: bool) -> None:
    driver._set_coupling(device, "down", enabled)


def _valid_shift(octave_shift: Any) -> None:
    if (
        not isinstance(octave_shift, int)
        or isinstance(octave_shift, bool)
        or not -MAX_MIDI_NOTE <= octave_shift <= MAX_MIDI_NOTE
    ):
        raise ValueError("Coupler octave shift must be between -127 and 127")


def set_channel_couplers(
    driver: Any, couplers: Iterable[tuple[str, str, int]]
) -> None:
    """Set virtual routes as (output device, input device, semitone shift)."""
    normalized: list[tuple[str, str, int]] = []
    with driver._lock:
        for output_id, input_id, octave_shift in couplers:
            driver._require_device(output_id)
            driver._require_device(input_id)
            _valid_shift(octave_shift)
            normalized.append((output_id, input_id, octave_shift))
        driver._channel_couplers = list(dict.fromkeys(normalized))
        driver._keyboard_couplers = None
        driver._edge_couplers = []
        pending = retarget_held_notes(driver)
        driver._collect_unison()
    for message in pending:
        driver._send_keyboard_message(message)
    driver._flush_unison()


def set_keyboard_couplers(driver: Any, routes: Iterable[tuple]) -> None:
    """Set virtual routes as (output channel, input channel, semitone shift),
    with "bass" or "melody" appended for a route that takes only the lowest or
    highest key held on the input channel."""
    normalized: list[tuple[int, int, int]] = []
    edges: list[tuple[int, int, int, str]] = []
    with driver._lock:
        for output_channel, input_channel, octave_shift, *mode in routes:
            driver._validate_channel(output_channel)
            driver._validate_channel(input_channel)
            _valid_shift(octave_shift)
            route = (output_channel, input_channel, octave_shift)
            if not mode:
                normalized.append(route)
            elif mode in (["bass"], ["melody"]):
                edges.append((*route, mode[0]))
            else:
                raise ValueError("Coupler mode must be bass or melody")
        driver._keyboard_couplers = list(dict.fromkeys(normalized))
        driver._edge_couplers = list(dict.fromkeys(edges))
        driver._channel_couplers = None
        pending = retarget_held_notes(driver)
        driver._collect_unison()
    for message in pending:
        driver._send_keyboard_message(message)
    driver._flush_unison()


def set_input_zones(driver: Any, zones: Iterable[InputZone]) -> None:
    """Replace the input zones; held keys move to their new targets."""
    grouped: dict[str, list[InputZone]] = {}
    for zone in zones:
        grouped.setdefault(zone.device_id, []).append(zone)
    with driver._lock:
        if grouped == driver._input_zones:
            return
        driver._input_zones = grouped
        pending = retarget_held_notes(driver)
        driver._collect_unison()
    for message in pending:
        driver._send_keyboard_message(message)
    driver._flush_unison()


def set_transpose(driver: Any, semitones: int) -> None:
    if (
        not isinstance(semitones, int)
        or isinstance(semitones, bool)
        or not -MAX_TRANSPOSE <= semitones <= MAX_TRANSPOSE
    ):
        raise ValueError("Transposition must be between -11 and 11 semitones")
    with driver._lock:
        if driver._transpose == semitones:
            return
        driver._transpose = semitones
        pending = retarget_held_notes(driver)
        driver._collect_unison()
    for message in pending:
        driver._send_keyboard_message(message)
    driver._flush_unison()


def set_key_options(driver: Any, options: Mapping[int, KeyOptions]) -> None:
    """Replace the keyboard options (logical channel -> ``KeyOptions``, the
    full set); held keys move."""
    wanted = {c: o for c, o in options.items() if o != KeyOptions()}
    with driver._lock:
        for channel in wanted:
            driver._validate_channel(channel)
        if driver._key_options == wanted:
            return
        driver._key_options = wanted
        pending = retarget_held_notes(driver)
        driver._collect_unison()
    for message in pending:
        driver._send_keyboard_message(message)
    driver._flush_unison()


def _coupling(driver: Any) -> bool:
    return (
        driver._channel_couplers is not None
        or driver._keyboard_couplers is not None
    )


def _channel_routes(driver: Any) -> list[tuple[int, int, int]]:
    """Coupler routes as (output channel, input channel, semitones)."""
    if driver._keyboard_couplers is not None:
        return driver._keyboard_couplers
    channels = driver._channels
    return [
        (channels[output_id], channels[input_id], octave_shift)
        for output_id, input_id, octave_shift in driver._channel_couplers or ()
        if output_id in channels and input_id in channels
    ]


def _source_notes(
    driver: Any, key: tuple[str, int, int]
) -> list[tuple[int, int]]:
    """The (keyboard channel, note) pairs a physical key plays by itself,
    transposed; notes outside 0..127 are dropped."""
    shift = driver._transpose
    return [
        (channel, note + shift)
        for channel, note in _key_notes(driver, key)
        if MIN_MIDI_NOTE <= note + shift <= MAX_MIDI_NOTE
    ]


def _key_notes(
    driver: Any, key: tuple[str, int, int]
) -> list[tuple[int, int]]:
    device_id, physical_channel, note = key
    if device_id in (sostenuto.HELD, accompaniment.KEY):  # keyboard notes
        return [(physical_channel, note)]
    return _apply_key_options(driver, _arriving_notes(driver, key))


def _apply_key_options(
    driver: Any, notes: list[tuple[int, int]]
) -> list[tuple[int, int]]:
    result: list[tuple[int, int]] = []
    for channel, note in notes:
        options = driver._key_options.get(channel)
        if options is not None:
            note = map_key(options, note)
        if note is not None:
            result.append((channel, note))
    return result


def _arriving_notes(
    driver: Any, key: tuple[str, int, int]
) -> list[tuple[int, int]]:
    """The (keyboard channel, note) pairs a device key arrives on."""
    device_id, physical_channel, note = key
    if device_id == VIRTUAL:  # no input zones: the keyboard itself
        return [(physical_channel + 1, note)]
    zones = driver._input_zones.get(device_id)
    if zones is not None:
        return zone_targets(zones, device_id, [NOTE_ON | physical_channel, note, 0])
    channel = driver._channels[device_id]
    if not _coupling(driver):
        channel = driver.channel_mapping_strategy.to_logical_channel(
            device_id, physical_channel, channel
        ) + 1
    return [(channel, note)]


def _held_outputs(driver: Any, key: tuple[str, int, int]) -> list[tuple[int, int]]:
    """Output (channel, note) pairs a held key should currently sound."""
    device_id = key[0]
    outputs: list[tuple[int, int]] = []
    for channel, note in _source_notes(driver, key):
        if not _coupling(driver):
            notes = sorted({note, *driver._coupled_notes(device_id, note)})
            outputs.extend((channel, value) for value in notes)
            continue
        routes = [
            (output, shift)
            for output, source, shift in _channel_routes(driver)
            if source == channel
        ]
        own = (driver._channel_coupler_outputs(channel, note, routes)
               if routes else [])
        extreme = _own_edge(driver, key, channel, note)
        if extreme is not None:  # "I B" / "I M" narrow the keyboard's own playing
            own = [o for o in own if o != (channel, note)]
            if extreme:
                own.append((channel, note))
        outputs.extend(own)
        outputs.extend(_edge_outputs(driver, key, channel, note))
    return list(dict.fromkeys(outputs))


def _held_on(
    driver: Any, key: tuple[str, int, int], channel: int
) -> list[int]:
    """The notes held on ``channel`` (``key`` counts even before it is
    recorded)."""
    return [
        note
        for other in {key, *driver._note_holds.held_keys()}
        for other_channel, note in _source_notes(driver, other)
        if other_channel == channel
    ]


def _is_edge(note: int, held: list[int], mode: str) -> bool:
    return note == (min(held) if mode == "bass" else max(held))


def _own_edge(
    driver: Any, key: tuple[str, int, int], channel: int, note: int
) -> bool | None:
    """With a bass / melody coupler of ``channel`` onto itself: whether ``note``
    is a key it lets through. None without one."""
    modes = [mode for output, source, _, mode in driver._edge_couplers
             if output == source == channel]
    if not modes:
        return None
    held = _held_on(driver, key, channel)
    return any(_is_edge(note, held, mode) for mode in modes)


def _edge_outputs(
    driver: Any, key: tuple[str, int, int], channel: int, note: int
) -> list[tuple[int, int]]:
    """Bass / melody outputs of ``note`` when it is the lowest / highest key
    held on ``channel`` (``key`` counts even before it is recorded)."""
    routes = [r for r in driver._edge_couplers if r[1] == channel != r[0]]
    if not routes:
        return []
    held = _held_on(driver, key, channel)
    return [
        (output, note + shift)
        for output, _, shift, mode in routes
        if _is_edge(note, held, mode)
        and MIN_MIDI_NOTE <= note + shift <= MAX_MIDI_NOTE
    ]


def unison_notes(driver: Any) -> set[tuple[int, int]]:
    """The (keyboard channel, note) pairs held keys play at unison: their own
    (with couplers, only through the keyboard's own unison), and those of
    unison and bass / melody couplers without an octave. Octave couplers add
    nothing. The caller holds the lock."""
    notes: set[tuple[int, int]] = set()
    for key, press in driver._note_holds.presses():
        notes.update(_unison_targets(driver, key).intersection(press.outputs))
    return {n for n in notes if n[0] not in RESERVED_LOGICAL_CHANNELS}


def direct_notes(driver: Any) -> set[tuple[int, int]]:
    """The (keyboard channel, note) pairs held keys play on their own keyboard,
    couplers left out, "I B" / "I M" too. The caller holds the lock."""
    narrowed = {source for output, source, _, _ in driver._edge_couplers
                if output == source}
    notes: set[tuple[int, int]] = set()
    for key, press in driver._note_holds.presses():
        notes.update(
            (channel, note) for channel, note in _source_notes(driver, key)
            if channel in narrowed or (channel, note) in press.outputs)
    return {n for n in notes if n[0] not in RESERVED_LOGICAL_CHANNELS}


def _unison_targets(
    driver: Any, key: tuple[str, int, int]
) -> set[tuple[int, int]]:
    targets: set[tuple[int, int]] = set()
    for channel, note in _source_notes(driver, key):
        if not _coupling(driver):
            targets.add((channel, note))
            continue
        unison = {
            (output, note)
            for output, source, shift in _channel_routes(driver)
            if source == channel and shift == 0
        }
        extreme = _own_edge(driver, key, channel, note)
        if extreme is not None:
            unison.discard((channel, note))
            if extreme:
                unison.add((channel, note))
        targets.update(unison)
        targets.update(
            output for output in _edge_outputs(driver, key, channel, note)
            if output[1] == note
        )
    return targets


def _note_message(
    output: tuple[int, int], command: int, velocity: int
) -> list[int]:
    channel, note = output
    return [command | (channel - 1), note, velocity]


def virtual_key(driver: Any, channel: int, note: int, on: bool) -> list[list[int]]:
    """Messages for an on-screen key of keyboard ``channel`` (1..16); a press
    of a held key and a release of a free one do nothing. Caller holds the
    lock."""
    key = (VIRTUAL, channel - 1, note)
    if (key in driver._note_holds.held_keys()) == on:
        return []
    status = (NOTE_ON if on else NOTE_OFF) | (channel - 1)
    return couple_message(
        driver, VIRTUAL, [status, note, _VIRTUAL_VELOCITY if on else 0])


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
        messages = []
        if driver._sostenuto:
            messages = sostenuto.before_press(
                driver, [channel for channel, _ in _key_notes(driver, key)])
            driver._collect_unison()  # a new group strikes the same note again
        started = driver._note_holds.press(
            key, velocity, _held_outputs(driver, key)
        )
        messages.extend(_note_message(o, NOTE_ON, velocity) for o in started)
    else:
        messages = []
        pressed = driver._note_holds.first_press(key)
        if pressed is not None and driver._sostenuto:
            messages = [
                _note_message(o, NOTE_ON, pressed.velocity)
                for o in sostenuto.before_release(
                    driver, _key_notes(driver, key), pressed.velocity)
            ]
        released = driver._note_holds.release(key)
        if released is not None:
            _, stopped = released
        else:  # Note Off for a key we never saw pressed
            stopped = _held_outputs(driver, key)
        messages.extend(_note_message(o, command, velocity) for o in stopped)
    if driver._accompanist is not None:
        on = command == NOTE_ON and velocity > 0
        for channel, source in _key_notes(driver, key):
            if channel == driver._accompanist_channel:
                # Asked once the melody is on its way (driver).
                driver._accompaniment_pending.append(
                    (source, on, velocity if on else 0))
    if driver._edge_couplers:  # another key may now be the lowest / highest
        messages.extend(retarget_held_notes(driver))
    driver._collect_unison()
    return messages


def _plain_messages(
    driver: Any, device_id: str, message: list[int]
) -> list[list[int]]:
    status = message[0]
    if not _coupling(driver):
        return [driver._map_to_logical(device_id, message.copy())]
    own = driver._channels[device_id]
    routes = [o for o, source, _ in _channel_routes(driver) if source == own]
    if not routes:
        return []
    result = []
    for channel in dict.fromkeys([own, *routes]):
        routed = message.copy()
        if 0x80 <= status < 0xF0:
            routed[0] = (status & STATUS_COMMAND_MASK) | (channel - 1)
        result.append(routed)
    return result


def retarget_held_notes(driver: Any) -> list[list[int]]:
    """Messages for held keys after couplers or zones changed; caller holds
    the lock."""
    stopped, started = driver._note_holds.retarget(
        lambda key: _held_outputs(driver, key)
    )
    messages = []
    for _, _, outputs in stopped:
        messages.extend(_note_message(o, NOTE_OFF, 0) for o in outputs)
    for _, press, outputs in started:
        messages.extend(_note_message(o, NOTE_ON, press.velocity) for o in outputs)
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
    input_channel: int,
    note: int,
    routes: list[tuple[int, int]],
) -> list[tuple[int, int]]:
    outputs = [(input_channel, note)]
    seen = set(outputs)
    for output_channel, octave_shift in routes:
        shifted_note = note + octave_shift
        if not MIN_MIDI_NOTE <= shifted_note <= MAX_MIDI_NOTE:
            continue
        output = (output_channel, shifted_note)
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
        pending = [] if _coupling(driver) else retarget_held_notes(driver)
        driver._collect_unison()
    for message in pending:
        driver._send_keyboard_message(message)
    driver._flush_unison()
