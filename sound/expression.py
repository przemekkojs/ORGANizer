"""Swell and tremolo curves (no numpy)."""
from __future__ import annotations

from dataclasses import dataclass

SWELL_CLOSED_DB = -24.0
SWELL_CURVE = 2.0
SWELL_CLOSED_CUTOFF_HZ = 1500.0
SWELL_OPEN_CUTOFF_HZ = 20000.0
_MAX_VALUE = 127


@dataclass(frozen=True)
class SwellParams:
    gain: float
    cutoff_hz: float
    wet: float


OPEN_SWELL = SwellParams(1.0, SWELL_OPEN_CUTOFF_HZ, 0.0)


def swell_params(value: int | None) -> SwellParams:
    """Bus parameters for a swell position 0..127; ``None`` is open."""
    if value is None or value >= _MAX_VALUE:
        return OPEN_SWELL
    p = max(value, 0) / _MAX_VALUE
    gain_db = SWELL_CLOSED_DB * (1.0 - p) ** SWELL_CURVE
    cutoff = (SWELL_CLOSED_CUTOFF_HZ
              * (SWELL_OPEN_CUTOFF_HZ / SWELL_CLOSED_CUTOFF_HZ) ** p)
    return SwellParams(10.0 ** (gain_db / 20.0), cutoff, 1.0)


@dataclass(frozen=True)
class TremoloParams:
    rate_hz: float = 5.6
    pitch_cents: float = 10.0
    amp_depth: float = 0.18
    tone_depth: float = 0.15


DEFAULT_TREMOLO = TremoloParams()
