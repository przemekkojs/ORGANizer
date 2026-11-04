"""Voice types, footage parsing, display labels and organ-style ordering."""

import re
from enum import Enum
from fractions import Fraction


class VoiceType(str, Enum):
    # Declaration order is the sort order.
    FLUTE = "flute"
    STRING = "string"
    PRINCIPAL = "principal"
    MIXTURE = "mixture"
    REED = "reed"


VOICE_TYPE_LABELS: dict[VoiceType, str] = {
    VoiceType.FLUTE: "Flue – Flute",
    VoiceType.STRING: "Flue – String",
    VoiceType.PRINCIPAL: "Flue – Principal",
    VoiceType.MIXTURE: "Mixture",
    VoiceType.REED: "Reed",
}

_FOOTAGE_RE = re.compile(r"^\d+(\s+\d+/\d+)?'?$|^\d+/\d+'?$")
_TYPE_ORDER = {voice_type: index for index, voice_type in enumerate(VoiceType)}


class _Unset:
    def __repr__(self) -> str:
        return "UNSET"


UNSET = _Unset()


def normalize_footage(text: str | None) -> str | None:
    if text is None:
        return None
    text = text.strip()
    if not text:
        return None
    if not _FOOTAGE_RE.match(text):
        raise ValueError("Footage must be a number like 8, 2 2/3 or 1/2")
    return " ".join(text.rstrip("'").split())


def footage_value(footage: str | None) -> Fraction | None:
    if footage is None:
        return None
    return sum((Fraction(part) for part in footage.split()), Fraction(0))


def voice_label(voice) -> str:
    if voice.footage is None:
        return voice.name
    return f"{voice.name} {voice.footage}'"


def voice_sort_key(voice) -> tuple:
    value = footage_value(voice.footage)
    return (
        value is None,
        -(value or 0),
        _TYPE_ORDER[voice.voice_type],
        voice.name.casefold(),
        voice.voice_id,
    )
