"""Pipe pitch formula."""
from __future__ import annotations

from fractions import Fraction

from sound.tuning import DEFAULT_FOOTAGE, EQUAL_440, Tuning


def pipe_frequency(note: int, footage: Fraction | None,
                   tuning: Tuning = EQUAL_440) -> float:
    """Frequency in Hz of MIDI ``note`` for a rank of the given footage (8' = concert pitch)."""
    return tuning.pipe_frequency(note, footage)
