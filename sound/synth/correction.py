"""Applying a fit's harmonic correction to a pipe (only in editions with `fit`)."""
from __future__ import annotations

from sound.synth.fit_data import Correction, correction_at, key_harmonic_db, upper_db


def corrected(amps: list[float], correction: Correction, note: int, rank: float) -> list[float]:
    """``amps`` with the fit applied: a single-rank pipe by its own harmonics, a mixture
    rank by the harmonics of the key. Applied after normalising, so level changes stay."""
    row = correction_at(correction, note)
    if rank:
        db = [key_harmonic_db(row, rank * n) for n in range(1, len(amps) + 1)]
    else:
        above = upper_db(row)
        db = [row[i] if i < len(row) else above for i in range(len(amps))]
    return [a * 10.0 ** (d / 20.0) for a, d in zip(amps, db)]
