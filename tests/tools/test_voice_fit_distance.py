import numpy as np
import pytest
from scipy import signal

from tools.voice_fit.distance import (Scales, mfcc_rmse, modulation_distance, multiscale_distance, neighbour_scales,
                                      primary, secondary)
from tools.voice_fit.features import extract
from tools.voice_fit.metric import avg_spectrum
from tools.voice_fit.samples import Sample

RATE = 48000


def live_tone(f0, seconds=3.0, seed=0):
    """Harmonics with slowly wandering levels plus a little breath noise: a stand-in for a recorded pipe."""
    rng = np.random.default_rng(seed)
    n = int(RATE * seconds)
    t = np.arange(n) / RATE
    sos = signal.butter(2, 6.0, fs=RATE, output="sos")
    x = np.zeros(n)
    for k in range(1, 15):
        wander = 1.0 + 0.4 * signal.sosfilt(sos, rng.standard_normal(n)) * 8.0
        x += wander * np.sin(2 * np.pi * f0 * k * t + rng.uniform(0, 6.28)) / k
    return x + 0.01 * rng.standard_normal(n)


def static_copy(x, f0):
    amps = avg_spectrum(x, RATE, f0, 14)
    t = np.arange(len(x)) / RATE
    return sum(a * np.sin(2 * np.pi * f0 * (k + 1) * t) for k, a in enumerate(amps))


def make_sample(midi, seed):
    f0 = 440.0 * 2.0 ** ((midi - 69) / 12.0)
    x = live_tone(f0, seed=seed)
    return Sample("principal", midi, None, RATE, x, slice(0, len(x)), slice(0, 1), f0, f0, ())


def test_identical_features_give_zero():
    f = extract(live_tone(262.0), RATE)
    assert mfcc_rmse(f, f) == 0.0
    assert modulation_distance(f, f) == 0.0
    assert multiscale_distance(f, f) == pytest.approx(0.0, abs=1e-9)


def test_dead_copy_is_farther_than_second_half():
    x = live_tone(262.0, seconds=3.0)
    n = len(x) // 2
    a, b = extract(x[:n], RATE), extract(x[n:], RATE)
    dead = extract(static_copy(x[:n], 262.0), RATE)
    s = Scales(1.0, 1.0, 1.0)
    assert primary(a, b, s) < primary(a, dead, s)
    assert secondary(a, b, s) < secondary(a, dead, s)


def test_neighbour_scales_positive():
    s = neighbour_scales([make_sample(m, m) for m in (60, 61, 62)])
    assert s.mfcc > 0 and s.mod > 0 and s.multi > 0


def test_neighbour_scales_needs_a_pair():
    with pytest.raises(ValueError):
        neighbour_scales([make_sample(60, 1)])
    with pytest.raises(ValueError):
        neighbour_scales([make_sample(60, 1), make_sample(64, 2)])
