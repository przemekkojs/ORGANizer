"""The harmonic correction of a fitted voice (no numpy).

``Correction``: one row per keyboard knot (`FIT_KNOTS`), one dB value per
harmonic 1..`FIT_HARMONICS`.
"""
from __future__ import annotations

import math
from collections.abc import Sequence

from sound.synth.voicing import LEVEL_KNOTS

FIT_KNOTS = LEVEL_KNOTS
FIT_HARMONICS = 32
MAX_CORRECTION_DB = 24.0
_UPPER_FROM = 24  # harmonics above 32 follow the mean of 25..32

Correction = tuple[tuple[float, ...], ...]


def clean_correction(raw: object) -> Correction | None:
    """A correction of the right shape with finite values, clamped; else ``None``."""
    if not isinstance(raw, (list, tuple)) or len(raw) != len(FIT_KNOTS):
        return None
    rows = []
    for row in raw:
        if not isinstance(row, (list, tuple)) or len(row) != FIT_HARMONICS:
            return None
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)
               for v in row):
            return None
        rows.append(tuple(min(MAX_CORRECTION_DB, max(-MAX_CORRECTION_DB, float(v))) for v in row))
    return tuple(rows)


def correction_at(correction: Correction, note: int) -> tuple[float, ...]:
    """The row at MIDI ``note``: linear between knots, flat outside."""
    if note <= FIT_KNOTS[0]:
        return correction[0]
    if note >= FIT_KNOTS[-1]:
        return correction[-1]
    i = max(k for k in range(len(FIT_KNOTS) - 1) if FIT_KNOTS[k] <= note)
    t = (note - FIT_KNOTS[i]) / (FIT_KNOTS[i + 1] - FIT_KNOTS[i])
    return tuple(a * (1.0 - t) + b * t for a, b in zip(correction[i], correction[i + 1]))


def key_harmonic_db(values: Sequence[float], k: float) -> float:
    """The value at harmonic ``k`` of the key: linear between integers, 0 outside 1..32."""
    if not 1.0 <= k <= len(values):
        return 0.0
    low = int(k)
    t = k - low
    if t <= 0.0:
        return values[low - 1]
    return values[low - 1] * (1.0 - t) + values[low] * t


def upper_db(values: Sequence[float]) -> float:
    top = values[_UPPER_FROM:]
    return sum(top) / len(top)
