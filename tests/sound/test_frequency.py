from fractions import Fraction

import pytest

from sound.frequency import DEFAULT_FOOTAGE, pipe_frequency


@pytest.mark.parametrize("footage,expected", [
    (Fraction(8), 440.0),
    (Fraction(4), 880.0),
    (Fraction(2), 1760.0),
    (Fraction(16), 220.0),
    (Fraction(8, 3), 1320.0),
])
def test_pipe_frequency_by_footage(footage, expected):
    assert pipe_frequency(69, footage) == pytest.approx(expected)


def test_none_footage_is_default():
    assert DEFAULT_FOOTAGE == Fraction(8)
    assert pipe_frequency(60, None) == pipe_frequency(60, Fraction(8))


@pytest.mark.parametrize("footage", [Fraction(0), Fraction(-4)])
def test_non_positive_footage_falls_back(footage):
    assert pipe_frequency(69, footage) == pytest.approx(440.0)
