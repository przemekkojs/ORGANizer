"""Playback rate and gain of sampled layers (numpy-free).

The rule is plan 3's ``.voice`` rule: the rate depends on the target tuning,
the source tuning, the sounding note and the file/output rates, never on the
layer's recorded pitch, so celeste deviations survive.
"""
from __future__ import annotations

import math

from sound.tuning import Tuning
from voicelib.pitch import SourceTuning

SAMPLER_GAIN_DB = -12.0
# Natural detunes (celeste, temperament) are 0-40 cents in real sets, recordings that sit
# in the wrong slot start at about 70: from here a layer is corrected to its slot pitch.
MISMATCH_CENTS = 50.0


def playback_rate(sounding_note: int | None, file_rate: int, out_rate: int,
                  source: SourceTuning, target: Tuning, cents: float = 0.0) -> float:
    base = file_rate / out_rate * 2.0 ** (cents / 1200.0)
    if source.source == "unknown":
        return base
    a = target.a4 / source.a4_hz
    if sounding_note is None or target.temperament == "original":
        return base * a
    pc = sounding_note % 12
    return base * a * 2.0 ** ((target.key_cents(pc + 60) - source.offsets_cents[pc]) / 1200.0)


def layer_gain(gain_db: float, volume_db: float) -> float:
    return 10.0 ** ((gain_db + volume_db + SAMPLER_GAIN_DB) / 20.0)


def retune_cents(sounding_note: int | None, nominal_hz: float | None, pitch_hz: float | None,
                 source: SourceTuning) -> float:
    """Cents to add so a layer recorded far from its slot plays at the slot's pitch.

    0.0 for a natural deviation (kept, like a celeste), an unknown source tuning, or a
    layer without a recorded pitch.
    """
    if (source.source == "unknown" or sounding_note is None or not nominal_hz
            or not pitch_hz or nominal_hz <= 0 or pitch_hz <= 0):
        return 0.0
    deviation = (1200.0 * math.log2(pitch_hz / nominal_hz)
                 - 1200.0 * math.log2(source.a4_hz / 440.0)
                 - source.offsets_cents[sounding_note % 12])
    return -deviation if abs(deviation) >= MISMATCH_CENTS else 0.0
