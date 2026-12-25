"""Stored synthesizer values (hand parameters, fit correction), also in an
edition without the synthesizer: there a well-shaped value is kept unchanged."""
from __future__ import annotations

import math
from collections.abc import Mapping

import edition

_HARMONICS = 32  # per row of a correction (sound.synth.fit_data.FIT_HARMONICS)


def _number(value: object) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value))


def clean_overrides(data: object) -> dict[str, float]:
    if edition.SYNTH:
        from sound.synth.params import clean_overrides as clean
        return clean(data)
    if not isinstance(data, Mapping):
        return {}
    return {str(key): value for key, value in data.items() if _number(value)}


def clean_correction(data: object) -> tuple[tuple[float, ...], ...] | None:
    if edition.SYNTH:
        from sound.synth.fit_data import clean_correction as clean
        return clean(data)
    if not isinstance(data, (list, tuple)) or not data:
        return None
    for row in data:
        if not (isinstance(row, (list, tuple)) and len(row) == _HARMONICS
                and all(_number(value) for value in row)):
            return None
    return tuple(tuple(row) for row in data)
