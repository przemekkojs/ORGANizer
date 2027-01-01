"""Pitch rules of the synthesizer's balance."""
import math
from fractions import Fraction

import pytest

from sound.synth import balance
from sound.synth.layout import S_CHIFF_GAIN, S_NOISE_GAIN
from sound.synth.pipe import build_pipe_data, harmonic_amplitudes


def test_level_is_smooth():
    assert balance.level_db(261.63) == pytest.approx(-1.0, abs=1e-3)
    assert balance.level_db(2093.04) == pytest.approx(-6.0, abs=0.05)
    assert balance.level_db(32.7) > -0.05
    levels = [balance.level_db(100.0 * 2 ** (i / 12)) for i in range(65)]
    bends = [abs(a - 2 * b + c) for a, b, c in zip(levels, levels[1:], levels[2:])]
    assert max(bends) < 0.05


def test_slope_setting():
    balance.set_high_note_db(0.0)
    try:
        assert balance.level_db(4000.0) == 0.0
    finally:
        balance.set_high_note_db(balance.DEFAULT_HIGH_NOTE_DB)


def test_high_pipe_is_softer(monkeypatch):
    args = (1, "principal", 84, 1046.52, 0, 1.0, 48000)
    amps = harmonic_amplitudes(*args)
    statics = build_pipe_data(*args).statics
    level = balance.level_db(1046.52)
    monkeypatch.setattr(balance, "level_db", lambda f: 0.0)
    flat = harmonic_amplitudes(*args)
    for i in (0, 1, 8):
        assert amps[i] / flat[i] == pytest.approx(10 ** (level / 20), rel=1e-6)
    for i in (S_CHIFF_GAIN, S_NOISE_GAIN):
        assert statics[i] / build_pipe_data(*args).statics[i] == pytest.approx(10 ** (level / 20), rel=1e-5)


def test_the_highest_pipe_stays_audible():
    amps = harmonic_amplitudes(1, "flute", 96, 16744.0, 0, 1.0, 48000)
    assert 0.0 < amps[0] < 1.0


def db(x):
    return 10 ** (x / 20)


def test_low_weight():
    assert balance.low_weight(261.63) == 0.0 == balance.low_weight(130.0)
    assert balance.low_weight(130.0 / math.sqrt(2)) == pytest.approx(0.5)
    assert balance.low_weight(65.0) == 1.0 == balance.low_weight(8.0)


def test_low_pipe_gets_floored_and_boosted_harmonics():
    pure = [1.0, 0, 0, 0, 0, 0, 0.5]
    out = balance.reinforce(pure, 32.7)
    assert out == pytest.approx([1.0, db(-9), db(-13), db(-17), db(-21), db(-25), 0.5])
    rich = balance.reinforce([1.0, 0.9, 0, 0, 0, 0], 32.7)
    assert rich[1] == pytest.approx(0.9 * db(3))
    half = balance.reinforce(pure, 130.0 / math.sqrt(2))
    assert half[1] == pytest.approx(db(-12) * 0.5 * db(1.5))
    assert balance.reinforce(pure, 200.0) == pure


def test_sixteen_foot_flute_has_something_to_be_heard_by():
    amps = harmonic_amplitudes(1, "flute", 36, 32.7, 0, 1.0, 48000, jitter=False)
    assert amps[1] / amps[0] >= db(-9) * 0.999


def test_a_fit_moved_to_another_footage_sheds_the_balance_of_its_reference():
    zero = tuple((0.0,) * 32 for _ in range(6))
    moved = balance.rebase(zero, Fraction(2), Fraction(8))
    f2, f8 = 2093.0045, 523.2511  # c'' (knot 72) at 2' and 8'
    for n in (0, 1):
        assert moved[3][n] == pytest.approx(
            balance.level_db(f2) - balance.level_db(f8), abs=1e-3)
    assert balance.rebase(zero, Fraction(8), Fraction(8)) == zero


def test_the_reinforcement_of_a_low_reference_is_shed_too():
    zero = tuple((0.0,) * 32 for _ in range(6))
    moved = balance.rebase(zero, Fraction(16), Fraction(8))  # knot 36: 32.7 and 65.4 Hz
    assert moved[0][1] == pytest.approx(0.0, abs=0.1)  # both get (nearly) the full boost
    moved = balance.rebase(zero, Fraction(16), Fraction(4))  # 130.8 Hz: none
    shed = balance.level_db(32.7032) - balance.level_db(130.8128)
    assert moved[0][0] == pytest.approx(shed, abs=1e-3) == moved[0][6]
    assert moved[0][1] == pytest.approx(shed + 3.0, abs=1e-3)
