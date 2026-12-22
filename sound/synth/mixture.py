"""Mixture composition and breaks (no numpy)."""
from __future__ import annotations

import bisect
import math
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
