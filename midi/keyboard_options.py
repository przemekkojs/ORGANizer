"""Historical keyboard options: compass, short octave, no C#, inverted keys."""
from __future__ import annotations

from dataclasses import dataclass

# C/E short octave: the E key plays C, F# plays D, G# plays E; F, G and the
# keys from A (45) upwards play themselves, C great (36) .. D# are silent.
SHORT_OCTAVE = {40: 36, 41: 41, 42: 38, 43: 43, 44: 40}
_SHORT_OCTAVE_FIRST_PLAIN = 45
_LOWEST_CIS = 37  # C# great


@dataclass(frozen=True)
class KeyOptions:
    low: int | None = None  # lowest and highest key that plays, inclusive
    high: int | None = None
    short_octave: bool = False
    no_cis: bool = False
    inverted: bool = False  # only with both ``low`` and ``high``


def map_key(options: KeyOptions, note: int) -> int | None:
    """The note a pressed key plays, or ``None`` if it is silent: the range
    first, then inversion, then the short octave / missing C#."""
    if options.low is not None and note < options.low:
        return None
    if options.high is not None and note > options.high:
        return None
    if options.inverted and options.low is not None and options.high is not None:
        note = options.low + options.high - note
    if options.short_octave:
        if note >= _SHORT_OCTAVE_FIRST_PLAIN:
            return note
        return SHORT_OCTAVE.get(note)
    if options.no_cis and note == _LOWEST_CIS:
        return None
    return note
