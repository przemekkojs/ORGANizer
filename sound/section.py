"""The fixed voices: the Floating Division's stops and the accessories.

The one catalogue, used by the app and the engine; numpy-free. Their voice
numbers start above the user's 256, so they never take one of them.
"""
from __future__ import annotations

from dataclasses import dataclass

FIXED_VOICE_BASE = 256


@dataclass(frozen=True)
class FixedVoice:
    voice_id: int
    key: str
    name: str
    kind: str  # "reed" | "drone" | "struck" | "damped"
    voice_type: str
    footage: str
    manuals: bool = True  # which keyboards offer it
    pedal: bool = True
    low: int = 0  # the manual keys that play it
    high: int = 127
    pedal_low: int = 0
    pedal_high: int = 127
    pedal_shift: int = 0
    fold: int | None = None  # every key plays this note
    drone_notes: tuple[int, ...] = ()  # sounding while switched on, no key needed


STOPS = tuple(
    FixedVoice(FIXED_VOICE_BASE + index, key, name, "reed", "reed", footage)
    for index, (key, name, footage) in enumerate((
        ("chamade16", "Chamade", "16"), ("chamade8", "Chamade", "8"),
        ("chamade4", "Chamade", "4"), ("tuba8", "Tuba", "8"), ("tuba4", "Tuba", "4"))))

ACCESSORIES = (
    FixedVoice(261, "zimbelstern", "Zimbelstern", "drone", "principal", "1",
               drone_notes=(60,)),
    FixedVoice(262, "orage", "Subbass", "drone", "flute", "16", manuals=False,
               drone_notes=(36, 37, 38)),
    FixedVoice(263, "glocken", "Glocken", "struck", "flute", "4", pedal=False,
               low=48, high=84),
    FixedVoice(264, "celesta", "Celesta", "damped", "flute", "4", pedal=False,
               low=36, high=96),
    FixedVoice(265, "xylophone", "Xylophone", "struck", "flute", "4", pedal=False,
               low=48, high=84),
    FixedVoice(266, "grancassa", "Grancassa", "struck", "flute", "16", manuals=False,
               pedal_low=36, pedal_high=47, fold=36),
    FixedVoice(267, "bells", "Tubular bells", "struck", "flute", "8",
               low=48, high=79, pedal_low=36, pedal_high=67, pedal_shift=12),
)

_BY_ID = {voice.voice_id: voice for voice in (*STOPS, *ACCESSORIES)}


def fixed(voice_id: int) -> FixedVoice | None:
    return _BY_ID.get(voice_id)


def feed_range(voice: FixedVoice, pedal: bool) -> tuple[int, int, int]:
    """(lowest key, highest key, semitones added) on a manual or the pedal."""
    if pedal:
        return voice.pedal_low, voice.pedal_high, voice.pedal_shift
    return voice.low, voice.high, 0
