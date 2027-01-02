"""Swell and tremolo curves (no numpy)."""
from __future__ import annotations

import math
from dataclasses import dataclass

SWELL_SHAPES = ("quadratic", "linear", "sqrt", "log", "scurve")
DEFAULT_SWELL_SHAPE = "quadratic"
DEFAULT_SWELL_DEPTH_DB = 12.0
MAX_SWELL_DEPTH_DB = 48.0
# The closed box's cutoff follows the depth: 1500 Hz at 24 dB, open at 0 dB.
_REFERENCE_DEPTH_DB = 24.0
_REFERENCE_CUTOFF_HZ = 1500.0
MIN_CLOSED_CUTOFF_HZ = 800.0
SWELL_OPEN_CUTOFF_HZ = 20000.0
_MAX_VALUE = 127


@dataclass(frozen=True)
class SwellParams:
    gain: float
    cutoff_hz: float
    wet: float


OPEN_SWELL = SwellParams(1.0, SWELL_OPEN_CUTOFF_HZ, 0.0)


def swell_curve(shape: str, p: float) -> float:
    """How open the box is (0..1) at pedal position ``p`` (0..1)."""
    if shape == "linear":
        return p
    if shape == "sqrt":
        return math.sqrt(p)
    if shape == "log":
        return math.log10(1.0 + 9.0 * p)
    if shape == "scurve":
        return p * p * (3.0 - 2.0 * p)
    return 1.0 - (1.0 - p) ** 2


def swell_params(value: int | None, depth_db: float = DEFAULT_SWELL_DEPTH_DB,
                 shape: str = DEFAULT_SWELL_SHAPE) -> SwellParams:
    """Bus parameters for a swell position 0..127; ``None`` is open."""
    if value is None or value >= _MAX_VALUE:
        return OPEN_SWELL
    p = max(value, 0) / _MAX_VALUE
    gain_db = -depth_db * (1.0 - swell_curve(shape, p))
    closed = max(MIN_CLOSED_CUTOFF_HZ, SWELL_OPEN_CUTOFF_HZ
                 * (_REFERENCE_CUTOFF_HZ / SWELL_OPEN_CUTOFF_HZ)
                 ** (depth_db / _REFERENCE_DEPTH_DB))
    cutoff = closed * (SWELL_OPEN_CUTOFF_HZ / closed) ** p
    return SwellParams(10.0 ** (gain_db / 20.0), cutoff, 1.0)


@dataclass(frozen=True)
class TremoloParams:
    rate_hz: float = 5.6
    pitch_cents: float = 10.0
    amp_depth: float = 0.18
    tone_depth: float = 0.15


DEFAULT_TREMOLO = TremoloParams()
# Amplitude and tone follow the depth, up to twice their default.
MAX_TREMOLO_SHAPE_FACTOR = 2.0


def tremolo_depths(depth_cents: float | None) -> tuple[float, float, float]:
    """(pitch cents, amp depth, tone depth) for a depth; ``None`` = default."""
    pitch = DEFAULT_TREMOLO.pitch_cents if depth_cents is None else float(depth_cents)
    factor = min(pitch / DEFAULT_TREMOLO.pitch_cents, MAX_TREMOLO_SHAPE_FACTOR)
    return (pitch, DEFAULT_TREMOLO.amp_depth * factor,
            DEFAULT_TREMOLO.tone_depth * factor)
