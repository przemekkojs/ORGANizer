"""Pitch rules of the synthesizer's balance."""
import math

import pytest

from sound.synth import balance
from sound.synth.layout import S_CHIFF_GAIN, S_NOISE_GAIN
from sound.synth.pipe import build_pipe_data, harmonic_amplitudes


def test_level_falls_above_middle_c():
    assert balance.level_db(65.0) == 0.0 == balance.level_db(261.63)
    assert balance.level_db(523.26) == pytest.approx(-4.5)
    assert balance.level_db(2093.04) == pytest.approx(-13.5)
    assert balance.harmonic_db(2000.0) == 0.0
    assert balance.harmonic_db(8000.0) == pytest.approx(-4.5)


def test_high_pipe_is_softer_with_a_softer_top(monkeypatch):
    args = (1, "principal", 84, 1046.52, 0, 1.0, 48000)
    amps = harmonic_amplitudes(*args)
    statics = build_pipe_data(*args).statics
    monkeypatch.setattr(balance, "level_db", lambda f: 0.0)
    monkeypatch.setattr(balance, "harmonic_db", lambda f: 0.0)
    flat = harmonic_amplitudes(*args)
    assert amps[0] / flat[0] == pytest.approx(10 ** (-9 / 20), rel=1e-6)
    top = -9 - 2.25 * math.log2(2 * 1046.52 / 2000)
    assert amps[1] / flat[1] == pytest.approx(10 ** (top / 20), rel=1e-6)
    for i in (S_CHIFF_GAIN, S_NOISE_GAIN):
        assert statics[i] / build_pipe_data(*args).statics[i] == pytest.approx(10 ** (-9 / 20), rel=1e-5)


def test_the_highest_pipe_stays_audible():
    amps = harmonic_amplitudes(1, "flute", 96, 16744.0, 0, 1.0, 48000)
    assert 0.0 < amps[0] < 1.0
