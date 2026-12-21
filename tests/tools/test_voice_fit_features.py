import numpy as np

from tools.voice_fit.features import average, extract, interharmonic_db


def tone(f0, rate=48000, seconds=1.5, harmonics=12, seed=0):
    t = np.arange(int(rate * seconds)) / rate
    rng = np.random.default_rng(seed)
    return sum(np.sin(2 * np.pi * f0 * k * t + rng.uniform(0, 6.28)) / k for k in range(1, harmonics + 1) if f0 * k < rate * 0.45)


def close(a, b):
    return (np.allclose(a.mfcc, b.mfcc) and np.allclose(a.mod, b.mod) and np.allclose(a.weights, b.weights)
            and all(np.allclose(p, q) for p, q in zip(a.stft, b.stft)))


def test_gain_invariant():
    x = tone(262.0)
    assert close(extract(x, 48000), extract(3.0 * x, 48000))


def test_bass_is_finite():
    for rate in (48000, 44100):
        f = extract(tone(65.4, rate, harmonics=30), rate)
        for arr in (f.mfcc, f.mod, f.weights, *f.stft):
            assert np.isfinite(arr).all()


def test_tremolo_raises_modulation():
    x = tone(262.0)
    t = np.arange(len(x)) / 48000
    am = x * (1.0 + 0.3 * np.sin(2 * np.pi * 5.0 * t))
    steady, wobbly = extract(x, 48000), extract(am, 48000)
    assert wobbly.mod[:, 1].sum() > 2.0 * steady.mod[:, 1].sum()


def test_bands_above_nyquist_have_zero_weight():
    f = extract(tone(262.0, 22050), 22050)
    assert f.weights[-1] == 0.0
    assert not f.mod[-1].any()


def test_average_of_one_is_identity():
    f = extract(tone(262.0), 48000)
    assert close(average([f]), f)


def test_interharmonic_noise_rises():
    x = tone(262.0, harmonics=20)
    noisy = x + 0.5 * np.std(x) * np.random.default_rng(1).standard_normal(len(x))
    assert interharmonic_db(x, 48000, 262.0) < -50.0
    assert interharmonic_db(noisy, 48000, 262.0) > -35.0
