"""Playback rate and gain of sampled layers (numpy-free).

The rule is plan 3's ``.voice`` rule: the rate depends on the target tuning,
the source tuning, the sounding note and the file/output rates, never on the
layer's recorded pitch, so celeste deviations survive.
"""
from __future__ import annotations

from sound.tuning import Tuning
from voicelib.pitch import SourceTuning

SAMPLER_GAIN_DB = -12.0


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
