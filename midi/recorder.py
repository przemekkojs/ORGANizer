"""Recording and playing MIDI: a type-0 Standard MIDI File with one tick per
millisecond. Only channel messages are kept."""

from __future__ import annotations

import struct
import time
from collections.abc import Callable, Iterable
from pathlib import Path

from midi.constants import (
    NOTE_OFF,
    NOTE_ON,
    RESERVED_LOGICAL_CHANNELS,
    STATUS_CHANNEL_MASK,
    STATUS_COMMAND_MASK,
)

_TICKS_PER_QUARTER = 1000
_MICROSECONDS_PER_QUARTER = 1_000_000  # so a tick is one millisecond
_DATA_BYTES = {0x80: 2, 0x90: 2, 0xA0: 2, 0xB0: 2, 0xC0: 1, 0xD0: 1, 0xE0: 2}
MAX_FILE_BYTES = 16 * 1024 * 1024

Event = tuple[float, list[int]]  # (seconds from the start, message)
# Polyphonic pressure carries a take's unison notes (the Floating Division and
# the accessories): value 127 on, 0 off. It is never sent out.
UNISON_EVENT = 0xA0


def _track_notes(
    sounding: dict[tuple[int, int, int], None], message: list[int]
) -> None:
    """Follow which keyboard and unison notes are on. Notes on the reserved
    channels are registers: they are states, never closed."""
    command = message[0] & STATUS_COMMAND_MASK
    if command == UNISON_EVENT:
        if message[2] not in (0, 127):
            return
        kind, on = UNISON_EVENT, message[2] == 127
    elif command in (NOTE_ON, NOTE_OFF):
        kind, on = NOTE_ON, command == NOTE_ON and message[2] > 0
    else:
        return
    channel = message[0] & STATUS_CHANNEL_MASK
    if channel + 1 in RESERVED_LOGICAL_CHANNELS:
        return
    if on:
        sounding[kind, channel, message[1]] = None
    else:
        sounding.pop((kind, channel, message[1]), None)


def _note_offs(sounding: Iterable[tuple[int, int, int]]) -> list[list[int]]:
    return [[(NOTE_OFF if kind == NOTE_ON else kind) | channel, note, 0]
            for kind, channel, note in sounding]


class Recorder:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._events: list[Event] = []
        self._start = 0.0
        self._end: float | None = 0.0

    @property
    def recording(self) -> bool:
        return self._end is None

    def start(self) -> None:
        self._events = []
        self._start = self._clock()
        self._end = None

    def feed(self, message: Iterable[int]) -> None:
        """Any thread; ignored unless recording."""
        message = list(message)
        if not self.recording or not message:
            return
        length = _DATA_BYTES.get(message[0] & STATUS_COMMAND_MASK)
        if length is None or len(message) != length + 1:
            return
        self._events.append((self._clock() - self._start, message))

    def stop(self) -> None:
        if self.recording:
            self._end = self._clock() - self._start

    def events(self) -> list[Event]:
        """The take, with Note Offs for keys still down at its end."""
        events = list(self._events)
        sounding: dict[tuple[int, int, int], None] = {}
        for _, message in events:
            _track_notes(sounding, message)
        end = self._end if self._end is not None else self._clock() - self._start
        return events + [(end, message) for message in _note_offs(sounding)]

    def save(self, path: str | Path) -> None:
        self.stop()
        track = bytearray(b"\x00\xff\x51\x03")
        track += _MICROSECONDS_PER_QUARTER.to_bytes(3, "big")
        last = 0
        for seconds, message in self.events():
            tick = max(last, round(seconds * 1000))
            track += _variable_length(tick - last) + bytes(message)
            last = tick
        track += b"\x00\xff\x2f\x00"
        header = b"MThd" + struct.pack(">IHHH", 6, 0, 1, _TICKS_PER_QUARTER)
        Path(path).write_bytes(
            header + b"MTrk" + struct.pack(">I", len(track)) + track)


def _variable_length(value: int) -> bytes:
    result = [value & 0x7F]
    while value := value >> 7:
        result.append(0x80 | (value & 0x7F))
    return bytes(reversed(result))


class _Reader:
    def __init__(self, data: bytes) -> None:
        self.data, self.position = data, 0

    def take(self, count: int) -> bytes:
        end = self.position + count
        if end > len(self.data):
            raise ValueError("The MIDI file is cut short")
        chunk = self.data[self.position:end]
        self.position = end
        return chunk

    def number(self) -> int:
        value = 0
        for _ in range(4):
            byte = self.take(1)[0]
            value = (value << 7) | (byte & 0x7F)
            if byte < 0x80:
                return value
        raise ValueError("The MIDI file has a bad length")


def load(path: str | Path) -> list[Event]:
    """Channel messages of a .mid file with their times in seconds; ValueError
    when the file is not a readable MIDI file."""
    path = Path(path)
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError("The MIDI file is too large")
    reader = _Reader(path.read_bytes())
    if reader.take(4) != b"MThd":
        raise ValueError("This is not a MIDI file")
    header = reader.take(int.from_bytes(reader.take(4), "big"))
    if len(header) < 6:
        raise ValueError("This is not a MIDI file")
    _format, tracks, division = struct.unpack(">HHH", header[:6])
    if division == 0 or division & 0x8000:
        raise ValueError("MIDI files timed in frames are not supported")
    items: list[tuple[int, int, int, object]] = []  # tick, order, kind, value
    for _ in range(tracks):
        name = reader.take(4)
        body = reader.take(int.from_bytes(reader.take(4), "big"))
        if name == b"MTrk":
            _read_track(_Reader(body), items)
    items.sort(key=lambda item: item[:2])
    events: list[Event] = []
    tempo, last_tick, seconds = 500_000, 0, 0.0
    for tick, _order, kind, value in items:
        seconds += (tick - last_tick) * tempo / division / 1_000_000
        last_tick = tick
        if kind == 0:
            tempo = value
        else:
            events.append((seconds, value))
    return events


def _read_track(reader: _Reader, items: list) -> None:
    tick, status = 0, 0
    while reader.position < len(reader.data):
        tick += reader.number()
        byte = reader.take(1)[0]
        if byte == 0xFF:  # meta event
            kind = reader.take(1)[0]
            payload = reader.take(reader.number())
            if kind == 0x51 and len(payload) == 3:
                items.append((tick, len(items), 0, int.from_bytes(payload, "big")))
            elif kind == 0x2F:
                return
            status = 0
        elif byte in (0xF0, 0xF7):  # system exclusive: skipped
            reader.take(reader.number())
            status = 0
        else:
            if byte >= 0x80:
                status = byte
            else:
                reader.position -= 1  # running status
            length = _DATA_BYTES.get(status & STATUS_COMMAND_MASK)
            if length is None:
                raise ValueError("The MIDI file has an unknown event")
            data = reader.take(length)
            if any(value >= 0x80 for value in data):
                raise ValueError("The MIDI file has a bad data byte")
            items.append((tick, len(items), 1, [status, *data]))


class Player:
    """Sends a loaded take; the owner calls :meth:`tick` when it is due."""

    def __init__(
        self,
        send: Callable[[list[int]], None],
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._send = send
        self._clock = clock
        self._events: list[Event] = []
        self._next = 0
        self._start = 0.0
        self._sounding: dict[tuple[int, int, int], None] = {}

    @property
    def playing(self) -> bool:
        return self._next < len(self._events)

    def start(self, events: Iterable[Event]) -> None:
        self.stop()
        self._events = list(events)
        self._next = 0
        self._start = self._clock()

    def tick(self) -> float | None:
        """Send everything due; seconds until the next event, None at the end."""
        elapsed = self._clock() - self._start
        while self.playing:
            when, message = self._events[self._next]
            if when > elapsed + 1e-9:
                return when - elapsed
            self._next += 1
            _track_notes(self._sounding, message)
            self._send(list(message))
        return None

    def stop(self) -> None:
        self._events = []
        self._next = 0
        sounding, self._sounding = self._sounding, {}
        for message in _note_offs(sounding):
            self._send(message)
