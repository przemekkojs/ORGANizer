import numpy as np
import pytest

from tools.voice_fit.metric import avg_spectrum, fit_gain, lsd, objective, spectral_convergence

RATE = 48000


def harmonic_tone(f0, amps, seconds=1.0, phases=None, noise=0.0, seed=0):
    rng = np.random.default_rng(seed)
    t = np.arange(int(seconds * RATE)) / RATE
    x = np.zeros_like(t)
    for k, a in enumerate(amps, start=1):
        ph = 0.0 if phases is None else phases[k - 1]
        x += a * np.sin(2 * np.pi * f0 * k * t + ph)
    return x + noise * rng.standard_normal(len(t))


AMPS = [1.0 / n for n in range(1, 17)]


def test_identical_signals_zero_distance():
    s = avg_spectrum(harmonic_tone(220.0, AMPS), RATE, 220.0)
    assert spectral_convergence(s, s) == 0.0
    assert lsd(s, s) == 0.0
    assert objective(s, s) == 0.0


def test_amplitudes_are_calibrated():
    s = avg_spectrum(harmonic_tone(220.0, AMPS), RATE, 220.0)
    assert s[:16] == pytest.approx(AMPS, rel=0.03)
    assert np.all(s[16:] < 0.01)


def test_phase_and_noise_independent():
    rng = np.random.default_rng(3)
    ref = avg_spectrum(harmonic_tone(220.0, AMPS), RATE, 220.0)
    syn = avg_spectrum(harmonic_tone(220.0, AMPS, phases=rng.uniform(0, 6.28, 16), noise=0.003), RATE, 220.0)
    assert spectral_convergence(ref, syn) < 0.05


def test_sc_detects_brightness():
    ref = avg_spectrum(harmonic_tone(220.0, AMPS), RATE, 220.0)
    bright = list(AMPS)
    for n in range(8, 13):
        bright[n - 1] += 0.3
    assert spectral_convergence(ref, avg_spectrum(harmonic_tone(220.0, bright), RATE, 220.0)) > 0.2


def test_harmonics_above_nyquist_zero():
    s = avg_spectrum(harmonic_tone(5000.0, [1.0, 0.5, 0.3, 0.2]), RATE, 5000.0)
    assert np.all(s[4:] == 0.0)  # 25 kHz and up
    assert s[0] > 0.9


def test_fit_gain_recovers_scale():
    ref = np.array([1.0, 0.5, 0.25, 0.1])
    assert fit_gain([ref, ref * 2], [ref * 0.5, ref]) == pytest.approx(6.02, abs=0.1)


def test_short_signal_rejected():
    with pytest.raises(ValueError):
        avg_spectrum(np.zeros(100), RATE, 100.0)


def test_lsd_in_db():
    ref = np.array([1.0, 0.5, 0.25])
    assert lsd(ref, ref * 2.0) == pytest.approx(6.02, abs=0.01)
