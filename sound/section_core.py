"""Which pipes of the fixed voices (``sound.section``) should sound.

Each switched-on voice has feeds: the keys of keyboard channels that play it.
A pitch sounds once, however many feeds ask for it. The keys are the notes
reaching a channel at unison (``UnisonNote``); a drone needs none. Numpy-free;
the core starts and stops the pipes.
"""
from __future__ import annotations

from collections.abc import Container, Iterator, Mapping

from sound.protocol import SectionEntry, UnisonNote
from sound.section import FIXED_VOICE_BASE, fixed
from sound.spatial import Placement

BUS = "floating"  # the Floating Division's own bus (no keyboard has this id)
PLACEMENT = Placement("center", "top", "far", False)
# Orage rumbles from the pedal's place, on the pedal keyboard's bus.
_ON_THE_PEDAL = "orage"
# Synthesized pipes against a register's (``DEFAULT_GAIN``), tuned by ear: a
# chord on one high-pressure reed is louder than on the large organ's tutti;
# the three sub-bass pipes of Orage are only a rumble. Percussion and sample
# pipes bring their own gain.
_GAINS = {"chamade16": 8.0, "chamade8": 8.5, "chamade4": 13.0, "tuba8": 7.5, "tuba4": 9.0,
          "orage": 0.5}


def is_fixed(voice_id: int) -> bool:
    return voice_id >= FIXED_VOICE_BASE


# A sampled floating stop is recorded at a register's level; this is what lets
# it ride over the tutti like the synthesized one (the voice's volume adjusts it).
SAMPLED_STOP_GAIN = 4.0
# One drum, one star: a library voice plays its nearest key, whatever it is.
_ANY_KEY = ("zimbelstern", "grancassa")


def sampled_gain(voice_id: int) -> float:
    """The factor on a library sample's gain; 1 but for the floating stops."""
    info = fixed(voice_id)
    return SAMPLED_STOP_GAIN if info is not None and info.kind == "reed" else 1.0


def sampled_note(voice_id: int, pitch: int, keys: Container[int]) -> int:
    """The key of a library voice that plays ``pitch``."""
    info = fixed(voice_id)
    if info is None or info.key not in _ANY_KEY or not keys:
        return pitch
    return min(keys, key=lambda key: (abs(key - pitch), key))


def gain(voice_id: int) -> float:
    """The factor on a synthesized pipe's gain; 1 for the user's voices."""
    info = fixed(voice_id)
    return 1.0 if info is None else _GAINS.get(info.key, 1.0)


class Section:
    def __init__(self) -> None:
        self._feeds: dict[int, tuple] = {}  # switched-on voices only
        # Notes by (channel, direct): unison arrivals, or the own keys.
        self._held: dict[tuple[int, bool], set[int]] = {}

    def set_entries(self, entries: tuple[SectionEntry, ...]) -> None:
        self._feeds = {entry.voice_id: entry.feeds for entry in entries if entry.feeds}

    def note(self, msg: UnisonNote) -> None:
        notes = self._held.setdefault((msg.channel, msg.direct), set())
        if msg.on:
            notes.add(msg.note)
        else:
            notes.discard(msg.note)

    def release_all(self) -> None:
        """Forget the held notes; what is switched on stays."""
        self._held.clear()

    def forget_channel(self, channel: int) -> None:
        for direct in (False, True):
            self._held.pop((channel, direct), None)

    def is_on(self, voice_id: int) -> bool:
        return voice_id in self._feeds

    def pitches(self, voice_id: int) -> list[int]:
        """The pitches wanted now, lowest first."""
        feeds = self._feeds.get(voice_id)
        info = fixed(voice_id)
        if not feeds or info is None:
            return []
        if info.drone_notes:
            return list(info.drone_notes)
        wanted = set()
        for feed in feeds:
            held = self._held.get((feed.channel, feed.direct), ())
            if (feed.bass or feed.melody) and held:
                held = ([min(held)] if feed.bass else []) + (
                    [max(held)] if feed.melody else [])
            for note in held:
                if feed.low <= note <= feed.high:
                    wanted.add(info.fold if info.fold is not None else note + feed.shift)
        return sorted(p for p in wanted if 0 <= p <= 127)

    def reachable(self, voice_id: int, notes: range) -> list[int]:
        """The pitches the feeds can ask for from the keys ``notes`` (prewarm)."""
        feeds = self._feeds.get(voice_id)
        info = fixed(voice_id)
        if not feeds or info is None:
            return []
        if info.drone_notes:
            return list(info.drone_notes)
        if info.fold is not None:
            return [info.fold]
        return sorted({note + feed.shift for feed in feeds for note in notes
                       if feed.low <= note <= feed.high and 0 <= note + feed.shift <= 127})

    def keys(self, voices: Container[int], placements: Mapping[str, Placement]
             ) -> Iterator[tuple[str, int, int]]:
        """The mixer keys ``(bus owner, voice id, pitch)`` that should sound."""
        pedal = next((kb for kb, place in placements.items() if place.pedal), BUS)
        for voice_id in sorted(self._feeds):
            if voice_id not in voices:
                continue
            owner = pedal if fixed(voice_id).key == _ON_THE_PEDAL else BUS
            for pitch in self.pitches(voice_id):
                yield (owner, voice_id, pitch)

    def switched_on(self) -> list[int]:
        return sorted(self._feeds)
