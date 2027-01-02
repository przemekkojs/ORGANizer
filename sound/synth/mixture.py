"""Mixture ranks and breaks (no numpy). The engine plays ``sounding``; ``composition``,
``BREAKS`` and ``MIX_TOP_HZ`` only serve the fitting tools (tools/voice_fit)."""
from __future__ import annotations

import bisect
import math
import re
from collections.abc import Sequence
from fractions import Fraction

# Harmonic numbers of 8' (8', 4', 2 2/3', 2', 1 1/3', 1', 2/3', 1/2', 1/3', 1/4').
# No 5th harmonic (1 3/5'): the recorded mixture measured for the voice fitter has none.
LADDER = (1, 2, 3, 4, 6, 8, 12, 16, 24, 32)
MIX_TOP_HZ = 2534.0  # fitted (voice_fit); was 5000
MIN_INDEX = 1
DEFAULT_INDEX = 3  # 2'
RANK_FALL_DB = 1.82  # fitted (voice_fit); was 0.75
# Detected segments per stop layout: {(index into LADDER of the lowest rank at the lowest keys, rank count):
# ((first note, ranks), ...)}, sorted by note; a layout without an entry uses the formula below.
# Ranks in this table may be off the ladder: the recorded mixture has 5 1/3' (1.5) from F#5 up. That rank was
# read from the recordings' spectrum by hand; `mixture-breaks` only finds ladder ranks and would drop it.
# From `python -m tools.voice_fit mixture-breaks`; (3, 4) = the recorded 2', 4-rank mixture.
BREAKS: dict[tuple[int, int], tuple[tuple[int, tuple[float, ...]], ...]] = {(3, 4): ((36, (4, 6, 8, 12)), (48, (3, 4, 6, 8)), (60, (2, 3, 4, 6)), (78, (1.5, 2, 3, 4)), (84, (1, 1.5, 2, 3)),)}


def base_index(footage: Fraction | None) -> int:
    if footage is None or footage <= 0:
        return DEFAULT_INDEX
    target = math.log2(8.0 / float(footage))
    return min(range(len(LADDER)), key=lambda i: abs(math.log2(LADDER[i]) - target))


def default_choruses(footage: Fraction | None) -> int:
    return 4 if footage is None or footage >= 2 else 3


def composition(note: int, footage: Fraction | None, choruses: int) -> tuple[float, ...]:
    c = max(1, min(int(choruses), len(LADDER)))
    table = BREAKS.get((base_index(footage), c))
    if table:
        i = max(bisect.bisect_right([b[0] for b in table], note) - 1, 0)
        return table[i][1]
    b = note - note % 6
    f = 440.0 * 2.0 ** ((b - 69) / 12.0)
    s = min(base_index(footage), len(LADDER) - c)
    while s > MIN_INDEX and f * LADDER[s + c - 1] > MIX_TOP_HZ:
        s -= 1
    s = max(s, MIN_INDEX)
    return LADDER[s:s + c]


def rank_gains(ranks: tuple[float, ...]) -> tuple[float, ...]:
    raw = [10.0 ** (-RANK_FALL_DB * i / 20.0) for i in range(len(ranks))]
    norm = math.sqrt(sum(g * g for g in raw)) or 1.0
    return tuple(g / norm for g in raw)


Rank = tuple[str, str]  # (voice type, footage text)
RANK_TYPES = ("flute", "string", "principal", "reed")
MAX_RANKS = 10
# Quint and octave footages, lowest pitch first.
STEPS = tuple(Fraction(*f) for f in ((16, 1), (32, 3), (8, 1), (16, 3), (4, 1), (8, 3), (2, 1),
                                     (4, 3), (1, 1), (2, 3), (1, 2), (1, 3), (1, 4)))
LIMIT = 120  # no pipe above 2' on key c4 (MIDI 96), in semitones of an 8' key
_CORNETT = re.compile(r"\bcornett?\b", re.I)
_SESQUIALTERA = re.compile(r"\bsesquialt", re.I)
_RAUSCHPFEIFE = re.compile(r"\brausch ?pfeife", re.I)
_CORNETT_RANKS = (("flute", "8"), ("principal", "4"), ("flute", "2 2/3"), ("flute", "2"),
                  ("flute", "1 3/5"))


def footage_text(feet: Fraction) -> str:
    whole, rest = divmod(feet.numerator, feet.denominator)
    if not rest:
        return str(whole)
    part = f"{rest}/{feet.denominator}"
    return f"{whole} {part}" if whole else part


def _feet(text: str) -> Fraction:
    return sum((Fraction(part) for part in text.split()), Fraction(0))


def default_ranks(name: str, footage: Fraction | None, count: int | None) -> tuple[Rank, ...]:
    """The ranks a stop's name stands for; ``count`` = the ranks it names, if any."""
    if _CORNETT.search(name):
        return _CORNETT_RANKS[-max(3, min(count or 5, 5)):]
    if _SESQUIALTERA.search(name):
        return (("principal", "2 2/3"), ("principal", "1 3/5"))
    if _RAUSCHPFEIFE.search(name):
        return (("principal", "2 2/3"), ("principal", "2"))
    n = max(1, min(count or default_choruses(footage), MAX_RANKS))
    feet = float(footage) if footage and footage > 0 else 2.0
    start = min(range(len(STEPS)), key=lambda i: abs(math.log2(float(STEPS[i]) / feet)))
    start = min(start, len(STEPS) - n)
    return tuple(("principal", footage_text(f)) for f in STEPS[start:start + n])


def default_repeats(name: str) -> bool:
    return not _CORNETT.search(name)


def _too_high(note: int, feet: Fraction) -> bool:
    return note + 12.0 * math.log2(8.0 / float(feet)) > LIMIT + 1e-6


def sounding(note: int, ranks: Sequence[Rank], repeats: bool) -> tuple[Rank, ...]:
    """The ranks the key ``note`` plays, lowest pitch first. With ``repeats`` the
    quint and octave ranks rotate down the ladder when the highest passes the limit
    (types stay with their place); any other rank drops an octave by itself."""
    items = sorted(((kind, _feet(text)) for kind, text in ranks), key=lambda r: -r[1])
    if repeats:
        kinds = [kind for kind, feet in items if feet in STEPS]
        ladder = [feet for _kind, feet in items if feet in STEPS]
        others = []
        for kind, feet in items:
            if feet not in STEPS:
                while _too_high(note, feet):
                    feet *= 2
                others.append((kind, feet))
        while ladder and _too_high(note, ladder[-1]):
            lower = next((f for f in reversed(STEPS) if f > ladder[0]), None)
            if lower is None:
                break
            ladder = [lower, *ladder[:-1]]
        items = sorted([*zip(kinds, ladder), *others], key=lambda r: -r[1])
    return tuple((kind, footage_text(feet)) for kind, feet in items)
