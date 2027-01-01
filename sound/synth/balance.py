"""How loud a pipe is for its pitch (no numpy).

Every pipe is normalised to its type's level, so without these rules a high
pipe sounds far louder to the ear than a low one. The numbers were chosen by
ear (design of 2026-12-29).
"""
from __future__ import annotations

import math
from fractions import Fraction

from sound.synth.fit_data import FIT_KNOTS, Correction, clean_correction
from sound.tuning import EQUAL_440

LEVEL_FROM_HZ = 261.63  # c': pipes above it get softer
DEFAULT_HIGH_NOTE_DB = 2.0  # per octave; the treble itself is cut live (sound.treble)
KNEE_OCTAVES = 0.5  # how widely the corner at c' is spread
# The lowest pipes: harmonics 2..6 get at least this much of the fundamental, then a boost.
LOW_FROM_HZ = 130.0  # the weight is 0 here and 1 an octave lower
LOW_FLOORS_DB = (-12.0, -16.0, -20.0, -24.0, -28.0)
LOW_BOOST_DB = 3.0


_high_note_db = DEFAULT_HIGH_NOTE_DB


def set_high_note_db(db_per_octave: float) -> None:
    """The slope of pipes built from now on (the sound process only)."""
    global _high_note_db
    _high_note_db = float(db_per_octave)


def level_db(f0: float, slope: float | None = None) -> float:
    """Level of the pipe of fundamental ``f0``, 0 or less, without a corner."""
    slope = _high_note_db if slope is None else slope
    octaves = math.log2(f0 / LEVEL_FROM_HZ)
    knee = KNEE_OCTAVES * math.log2(1.0 + 2.0 ** (octaves / KNEE_OCTAVES))
    return -slope * knee if slope else 0.0


def low_weight(f0: float) -> float:
    """How much of the low-pipe reinforcement the pipe of ``f0`` gets, 0..1."""
    return min(1.0, max(0.0, math.log2(LOW_FROM_HZ / f0)))


def reinforce(amps: list[float], f0: float) -> list[float]:
    """``amps`` (fundamental first) with the harmonics of a low pipe filled out,
    so that an almost pure 16' is heard. Added on top of the normalised level."""
    out = list(amps)
    w = low_weight(f0)
    if w:
        boost = 10.0 ** (LOW_BOOST_DB * w / 20.0)
        for i, floor_db in enumerate(LOW_FLOORS_DB[:len(out) - 1], start=1):
            out[i] = max(out[i], out[0] * 10.0 ** (floor_db / 20.0) * w) * boost
    return out


def _pipe_db(f0: float, n: int) -> float:
    """What the rules above do to harmonic ``n`` of the pipe of ``f0``."""
    boost = LOW_BOOST_DB * low_weight(f0) if 2 <= n <= 1 + len(LOW_FLOORS_DB) else 0.0
    return level_db(f0, DEFAULT_HIGH_NOTE_DB) + boost


def rebase(correction: Correction, from_footage: Fraction | None,
           to_footage: Fraction | None) -> Correction:
    """A fit of a stop of one footage, for a stop of another.

    A correction is measured against the synth, so it undoes the balance at the
    recorded stop's pitch; this puts the balance of the other pitch in its place.
    (The floor under a low pipe's harmonics is left out: it is not a gain.)
    """
    rows = []
    for knot, row in zip(FIT_KNOTS, correction):
        a = EQUAL_440.pipe_frequency(knot, from_footage)
        b = EQUAL_440.pipe_frequency(knot, to_footage)
        rows.append(tuple(v + _pipe_db(a, n) - _pipe_db(b, n) for n, v in enumerate(row, start=1)))
    return clean_correction(tuple(rows))
