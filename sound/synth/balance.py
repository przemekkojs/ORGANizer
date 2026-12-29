"""How loud a pipe is for its pitch (no numpy).

Every pipe is normalised to its type's level, so without these rules a high
pipe sounds far louder to the ear than a low one. The numbers were chosen by
ear (design of 2026-12-29).
"""
from __future__ import annotations

import math

LEVEL_FROM_HZ = 261.63  # c': pipes above it get softer
LEVEL_DB_PER_OCTAVE = -4.5
HARMONIC_FROM_HZ = 2000.0  # harmonics above it get a further cut
HARMONIC_DB_PER_OCTAVE = -2.25


def _falling(f: float, start: float, db_per_octave: float) -> float:
    return db_per_octave * math.log2(f / start) if f > start else 0.0


def level_db(f0: float) -> float:
    """Level of the pipe of fundamental ``f0``, 0 or less."""
    return _falling(f0, LEVEL_FROM_HZ, LEVEL_DB_PER_OCTAVE)


def harmonic_db(fn: float) -> float:
    """Further level of a harmonic at ``fn`` Hz, 0 or less."""
    return _falling(fn, HARMONIC_FROM_HZ, HARMONIC_DB_PER_OCTAVE)
