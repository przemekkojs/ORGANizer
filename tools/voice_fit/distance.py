"""Distances between `Features` and the scales that make them comparable (numpy, scipy)."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction

import numpy as np
from scipy import signal

from tools.voice_fit.features import ANALYSIS_S, Features, extract
from tools.voice_fit.measure import steady_signal
from tools.voice_fit.render import analysis_f0
from tools.voice_fit.samples import Sample

LOG_FLOOR = 1e-4


@dataclass(frozen=True)
class Scales:
    mfcc: float
    mod: float
    multi: float


def mfcc_rmse(a: Features, b: Features) -> float:
    return float(np.sqrt(np.mean((a.mfcc - b.mfcc) ** 2)))


def modulation_distance(a: Features, b: Features) -> float:
    w = 0.5 * (a.weights + b.weights)
    return float(np.sqrt((w[:, None] * (a.mod - b.mod) ** 2).sum()))


def multiscale_distance(a: Features, b: Features) -> float:
    total = 0.0
    for p, q in zip(a.stft, b.stft):
        norm = float(np.linalg.norm(p))
        if norm == 0.0:
            continue
        denom = float(q @ q)
        q = q * (float(p @ q) / denom) if denom > 0.0 else q
        total += float(np.linalg.norm(p - q)) / norm
        floor = float(p.max()) * LOG_FLOOR
        total += float(np.mean(np.abs(np.log(p + floor) - np.log(q + floor))))
    return total


def primary(a: Features, b: Features, s: Scales) -> float:
    """The optimised distance: MFCC-RMSE and modulation, each in units of the neighbour distance."""
    return mfcc_rmse(a, b) / s.mfcc + modulation_distance(a, b) / s.mod


def secondary(a: Features, b: Features, s: Scales) -> float:
    """The control distance (never optimised): multi-scale STFT and modulation."""
    return multiscale_distance(a, b) / s.multi + modulation_distance(a, b) / s.mod


def neighbour_scales(samples: Sequence[Sample], limit: int = 12) -> Scales:
    """Median raw distance between adjacent recorded notes, the neighbour retuned to the reference's pitch."""
    by_note = {s.midi: s for s in samples}
    pairs = [(by_note[m], by_note[m + 1]) for m in sorted(by_note) if m + 1 in by_note]
    if not pairs:
        raise ValueError("neighbour scales need at least two adjacent notes")
    if len(pairs) > limit:
        pairs = [pairs[i] for i in np.linspace(0, len(pairs) - 1, limit).round().astype(int)]
    mfcc, mod, multi = [], [], []
    for ref, nb in pairs:
        ratio = Fraction(analysis_f0(nb) / analysis_f0(ref)).limit_denominator(600)
        x = steady_signal(ref)
        y = signal.resample_poly(steady_signal(nb), ratio.numerator, ratio.denominator)
        n = min(len(x), len(y), int(ANALYSIS_S * ref.rate))
        a, b = extract(x[:n], ref.rate), extract(y[:n], ref.rate)
        mfcc.append(mfcc_rmse(a, b))
        mod.append(modulation_distance(a, b))
        multi.append(multiscale_distance(a, b))
    return Scales(float(np.median(mfcc)), float(np.median(mod)), float(np.median(multi)))
