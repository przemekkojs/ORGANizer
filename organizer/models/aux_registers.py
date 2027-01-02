"""The switches of the Floating Division and the accessories.

An aux register behaves like a Tremolo: a hand state, a Crescendo
contribution and a General override, and no protocol note.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from sound.section import ACCESSORIES, STOPS

_SET_ID = re.compile(r"[a-z0-9][a-z0-9-]*")


def is_set_id(value) -> bool:
    """Whether ``value`` can name a set of WAV files (voicelib.percussion)."""
    return isinstance(value, str) and _SET_ID.fullmatch(value) is not None


def stop_key(voice_id: int) -> str:
    return f"stop:{voice_id}"


def couple_key(keyboard_id: str) -> str:
    return f"couple:{keyboard_id}"


ALL_KEYBOARDS = "all"  # couple:all, the floating stops on every keyboard


# The floating couplers take only the lowest / highest held key of a keyboard.
FLOATING_BASS = "floating:bass"
FLOATING_MELODY = "floating:melody"


def accessory_key(name: str, keyboard_id: str) -> str:
    return f"acc:{name}:{keyboard_id}"


def keys_for(keyboards) -> list[str]:
    """Every switch of an instrument with these keyboards."""
    keys = [stop_key(stop.voice_id) for stop in STOPS]
    for keyboard in keyboards:
        pedal = keyboard.keyboard_type == "Pedal"
        keys.append(couple_key(keyboard.object_id))
        keys.extend(accessory_key(item.key, keyboard.object_id) for item in ACCESSORIES
                    if (item.pedal if pedal else item.manuals))
    keys.append(couple_key(ALL_KEYBOARDS))
    keys.extend((FLOATING_BASS, FLOATING_MELODY))
    return keys


@dataclass
class AuxRegister:
    key: str
    enabled: bool = False
    crescendo_enabled: bool = False
    general_enabled: bool | None = field(default=None, repr=False, compare=False)
    # Runtime only: the effective state last announced to the listeners.
    announced: bool | None = field(default=None, repr=False, compare=False)

    @property
    def drawn(self) -> bool:
        base = self.enabled if self.general_enabled is None else self.general_enabled
        return base or self.crescendo_enabled

    @property
    def is_enabled(self) -> bool:
        return self.drawn
