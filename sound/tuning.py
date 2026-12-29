"""Tuning reference: A4 pitch and temperament (no numpy)."""
from __future__ import annotations

import math
from dataclasses import dataclass
from fractions import Fraction

from voicelib.temperaments import TEMPERAMENTS

PITCH_CLASSES = 12
DEFAULT_FOOTAGE = Fraction(8)
MIN_A4 = 380.0
MAX_A4 = 480.0

# Deviation from equal temperament in cents for pitch classes C..B, relative to A.
# "original": synth pipes have no source temperament, so they play equal.
TEMPERAMENT_CENTS: dict[str, tuple[float, ...]] = {
    **TEMPERAMENTS,
    "original": (0.0,) * PITCH_CLASSES,
}


@dataclass(frozen=True)
class Tuning:
    a4: float = 440.0
    temperament: str = "equal"

    def __post_init__(self) -> None:
        if not (math.isfinite(self.a4) and MIN_A4 <= self.a4 <= MAX_A4):
            raise ValueError(f"A4 must be {MIN_A4}..{MAX_A4} Hz, got {self.a4}")
        if self.temperament not in TEMPERAMENT_CENTS:
            raise ValueError(f"unknown temperament: {self.temperament!r}")

    def key_cents(self, note: int) -> float:
        """Cents from equal temperament for MIDI ``note``; 0 on every A."""
        offsets = TEMPERAMENT_CENTS[self.temperament]
        return offsets[note % PITCH_CLASSES] - offsets[9]

    def key_frequency(self, note: int) -> float:
        return (self.a4 * 2.0 ** ((note - 69) / 12.0)
                * 2.0 ** (self.key_cents(note) / 1200.0))

    def pipe_frequency(self, note: int, footage: Fraction | None) -> float:
        """Pitch of a rank: a pure multiple of the tempered 8' key."""
        if footage is None or footage <= 0:
            footage = DEFAULT_FOOTAGE
        return self.key_frequency(note) * float(DEFAULT_FOOTAGE / footage)


EQUAL_440 = Tuning()


def parse_footage(text: str | None) -> Fraction | None:
    """``"2 2/3"`` -> 8/3; missing or invalid -> ``None`` (plays as 8')."""
    if not text:
        return None
    parts = text.split()
    if not parts:
        return None
    try:
        return sum((Fraction(p) for p in parts), Fraction(0))
    except (ValueError, ZeroDivisionError):
        return None
