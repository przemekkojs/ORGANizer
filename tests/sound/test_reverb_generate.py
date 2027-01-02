import numpy as np
import pytest

from sound.reverb.generate import band_noise, generate_impulse
from sound.reverb.spec import BAND_EDGES_HZ, BUILTIN_SPECS, ReverbSpec

SR = 48000


def _rt60(x: np.ndarray, sample_rate: int = SR) -> float:
    """RT60 from the Schroeder backward integral (-5..-25 dB, extrapolated)."""
    edc = np.cumsum((x.astype(np.float64) ** 2)[::-1])[::-1]
    db = 10 * np.log10(edc / edc[0] + 1e-20)
    t = np.arange(len(x)) / sample_rate
    sel = (db <= -5) & (db >= -25)
    slope = np.polyfit(t[sel], db[sel], 1)[0]  # dB per second (negative)
    return -60.0 / slope


def _band(x: np.ndarray, lo: float, hi: float) -> np.ndarray:
    n = 2 * len(x)  # zero padded: the filter must not wrap the onset round
    spectrum = np.fft.rfft(x, n)
    f = np.fft.rfftfreq(n, 1 / SR)
    spectrum[(f < lo) | (f >= hi)] = 0
    return np.fft.irfft(spectrum, n)[: len(x)]


def test_generation_is_deterministic():
    a = generate_impulse(BUILTIN_SPECS["small"], SR)
    b = generate_impulse(BUILTIN_SPECS["small"], SR)
    assert all(np.array_equal(x, y) for x, y in zip(a, b))
    assert a[0].dtype == np.float32


def test_left_right_decorrelated():
    left, right = generate_impulse(BUILTIN_SPECS["medium"], SR)
    assert len(left) == len(right)
    corr = np.corrcoef(left, right)[0, 1]
    assert abs(corr) < 0.1


@pytest.mark.parametrize("name,lo,hi", [("small", 1.2, 1.8), ("medium", 3.0, 5.0), ("large", 5.0, 9.0)])
def test_rt60_per_size(name, lo, hi):
    left, _ = generate_impulse(BUILTIN_SPECS[name], SR)
    mid = _band(left, BAND_EDGES_HZ[1] * 1.5, BAND_EDGES_HZ[2] / 1.5)
    assert lo <= _rt60(mid) <= hi


def test_high_band_decays_faster():
    left, _ = generate_impulse(BUILTIN_SPECS["large"], SR)
    mid = _rt60(_band(left, 500, 2000))
    high = _rt60(_band(left, 8000, 16000))
    assert high < 0.5 * mid


def test_low_band_shorter_than_mid():
    left, _ = generate_impulse(BUILTIN_SPECS["large"], SR)
    assert _rt60(_band(left, 30, 150)) < _rt60(_band(left, 500, 2000))


def test_length_capped_at_10s():
    spec = ReverbSpec(20.0, (1, 1, 1, 1, 1), 0.0, 30.0, 1)
    left, _ = generate_impulse(spec, SR)
    assert len(left) <= 10 * SR


def test_pre_delay_is_silent():
    spec = ReverbSpec(1.0, (1, 1, 1, 1, 1), 20.0, 1.0, 1)
    left, _ = generate_impulse(spec, SR)
    assert not left[: int(0.02 * SR)].any()


def test_bands_add_back_to_the_noise():
    rng = np.random.default_rng(1)
    bands = band_noise(8192, SR, rng)
    again = np.random.default_rng(1).standard_normal(8192)
    assert np.allclose(sum(bands), again, atol=1e-9)


def test_spec_rejects_bad_band_count():
    with pytest.raises(ValueError):
        ReverbSpec(1.0, (1.0, 1.0), 0.0, 1.0, 1)


def test_each_channel_has_unit_energy():
    for channel in generate_impulse(BUILTIN_SPECS["medium"], SR):
        assert float(np.sum(channel.astype(np.float64) ** 2)) == pytest.approx(1.0, rel=1e-5)


def test_early_reflections_add_early_energy(monkeypatch):
    spec = BUILTIN_SPECS["medium"]
    start = int(spec.pre_delay_ms * 0.001 * SR)
    early = slice(start, start + int(0.08 * SR))

    def energy():
        return [float(np.sum(c[early].astype(np.float64) ** 2))
                for c in generate_impulse(spec, SR)]

    with_reflections = energy()
    monkeypatch.setattr("sound.reverb.generate._REFLECTION_AMPS", ())
    assert all(a > b for a, b in zip(with_reflections, energy()))
