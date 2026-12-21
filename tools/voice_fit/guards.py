"""Checks that the metric and a fit cannot be fooled: a recording must beat its own static copy."""
from __future__ import annotations

import numpy as np

from tools.voice_fit.distance import primary
from tools.voice_fit.features import ANALYSIS_S, extract
from tools.voice_fit.measure import steady_signal
from tools.voice_fit.metric import avg_spectrum
from tools.voice_fit.perceptual import PerceptualEvaluator
from tools.voice_fit.render import analysis_f0

MAX_NOTES = 8
MAX_HARMONICS = 400


def static_copy(x: np.ndarray, rate: int, f0: float) -> np.ndarray:
    """The recording's own average harmonic amplitudes as a perfectly periodic sum of sines (no noise, no movement)."""
    count = max(1, min(int(0.45 * rate // f0), MAX_HARMONICS))
    amps = avg_spectrum(x, rate, f0, count)
    t = np.arange(len(x)) / rate
    phases = np.random.default_rng(1).uniform(0.0, 2.0 * np.pi, count)
    out = np.zeros(len(x))
    for k in np.nonzero(amps)[0]:
        out += amps[k] * np.sin(2.0 * np.pi * (k + 1) * f0 * t + phases[k])
    return out


def static_check(evaluator: PerceptualEvaluator) -> tuple[float, float]:
    """(median primary distance of a recording's first half to its second half, and to its static copy)."""
    notes = evaluator.train
    if len(notes) > MAX_NOTES:
        notes = [notes[i] for i in np.linspace(0, len(notes) - 1, MAX_NOTES).round().astype(int)]
    real, dead = [], []
    for s in notes:
        x = steady_signal(s)
        n = min(len(x) // 2, int(ANALYSIS_S * s.rate))
        a, b = extract(x[:n], s.rate), extract(x[n:2 * n], s.rate)
        copy = extract(static_copy(x[:n], s.rate, analysis_f0(s)), s.rate)
        real.append(primary(a, b, evaluator.scales))
        dead.append(primary(a, copy, evaluator.scales))
    return float(np.median(real)), float(np.median(dead))
