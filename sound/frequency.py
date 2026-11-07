"""Pipe pitch formula."""
from __future__ import annotations

from fractions import Fraction

DEFAULT_FOOTAGE = Fraction(8)


def pipe_frequency(note: int, footage: Fraction | None) -> float:
    """Frequency in Hz of MIDI ``note`` for a rank of the given footage (8' = concert pitch)."""
    if footage is None or footage <= 0:
        footage = DEFAULT_FOOTAGE
    return 440.0 * 2.0 ** ((note - 69) / 12.0) * float(DEFAULT_FOOTAGE / footage)
