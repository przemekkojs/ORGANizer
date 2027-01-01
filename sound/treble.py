"""The response of the engine's treble shelf (numpy-free: the app draws it).

The same coefficients as `native/organ_engine/src/shelf.rs` at slope `SLOPE`.
"""
from __future__ import annotations

import cmath
import math

SLOPE = 0.5


def response_db(freq: float, hz: float, cut_db: float, sample_rate: int) -> float:
    """Level change at ``freq`` of a shelf centred on ``hz`` that cuts ``cut_db``."""
    if cut_db <= 0:
        return 0.0
    a = 10.0 ** (-cut_db / 40.0)
    w = math.tau * min(hz, 0.45 * sample_rate) / sample_rate
    sin, c = math.sin(w), -math.cos(w)
    k = math.sqrt(a) * sin * math.sqrt((a + 1 / a) * (1 / SLOPE - 1) + 2)
    b = (a * ((a + 1) - (a - 1) * c + k),
         -2 * a * ((a - 1) - (a + 1) * c),
         a * ((a + 1) - (a - 1) * c - k))
    den = ((a + 1) + (a - 1) * c + k,
           2 * ((a - 1) + (a + 1) * c),
           (a + 1) + (a - 1) * c - k)
    z = cmath.exp(-1j * math.tau * min(freq, 0.5 * sample_rate) / sample_rate)
    top = b[0] + b[1] * z + b[2] * z * z
    bottom = den[0] + den[1] * z + den[2] * z * z
    return 20.0 * math.log10(abs(top / bottom))
