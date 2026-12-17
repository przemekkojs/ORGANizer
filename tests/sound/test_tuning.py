import math
from fractions import Fraction

import pytest

from sound.frequency import pipe_frequency
from sound.tuning import EQUAL_440, TEMPERAMENT_CENTS, Tuning
from voicelib.temperaments import TEMPERAMENTS

PURE = 701.955
PYTHAGOREAN = 1200 * math.log2(3**12 / 2**19)
SYNTONIC = 1200 * math.log2(81 / 80)


def _from_fifths(fifths_cents: dict[int, float]) -> tuple[float, ...]:
    """Test helper: cents above C per pitch class -> deviation from 100 * pc."""
    return tuple((fifths_cents[pc] - 100 * pc + 600) % 1200 - 600 for pc in range(12))


def _chain(first: int, narrowed, amount: float) -> tuple[float, ...]:
    """Walk 11 fifths from `first` fifths off C; `narrowed` counts the lower notes."""
    above_c = {}
    cents = 0.0
    pure = 1200 * math.log2(3 / 2)
    for step in range(0, first, -1):
        cents -= pure - (amount if step - 1 in narrowed else 0.0)
    for step in range(first, first + 12):
        above_c[7 * step % 12] = cents % 1200
        cents += pure - (amount if step in narrowed else 0.0)
    return _from_fifths(above_c)


def _to_a(offsets):
    return tuple(offset - offsets[9] for offset in offsets)


def _check(name, derived):
    assert _to_a(TEMPERAMENT_CENTS[name]) == pytest.approx(_to_a(derived), abs=0.002)


def test_a4_is_exact_in_every_temperament():
    for temperament in TEMPERAMENT_CENTS:
        for a4 in (415.0, 440.0, 466.0):
            assert Tuning(a4, temperament).key_frequency(69) == a4


def test_equal_temperament_matches_the_old_formula():
    for note in range(128):
        assert Tuning().key_frequency(note) == pytest.approx(
            440 * 2 ** ((note - 69) / 12), rel=1e-12)


def test_table_is_the_shared_voicelib_one():
    assert set(TEMPERAMENT_CENTS) == set(TEMPERAMENTS) | {"original"}
    for name, offsets in TEMPERAMENTS.items():
        assert TEMPERAMENT_CENTS[name] is offsets


def test_werckmeister_iii_from_its_fifths():
    # C-G, G-D, D-A and B-F# narrowed by 1/4 Pythagorean comma
    assert PURE - PYTHAGOREAN / 4 == pytest.approx(PURE - 5.865, abs=0.001)
    _check("werckmeister3", _chain(-3, {0, 1, 2, 5}, PYTHAGOREAN / 4))


def test_kirnberger_iii_from_its_fifths():
    # C-G-D-A-E narrowed by 1/4 syntonic comma, the schisma on F#-C#
    assert PURE - SYNTONIC / 4 == pytest.approx(696.578, abs=0.001)
    _check("kirnberger3", _chain(-5, range(0, 4), SYNTONIC / 4))


def test_vallotti_from_its_fifths():
    # F-C-G-D-A-E-B narrowed by 1/6 Pythagorean comma
    assert PURE - PYTHAGOREAN / 6 == pytest.approx(698.045, abs=0.001)
    _check("vallotti", _chain(-3, range(-1, 5), PYTHAGOREAN / 6))


def test_meantone_from_its_fifths():
    # Eb..G# all narrowed by 1/4 syntonic comma
    _check("meantone4", _chain(-3, range(-3, 8), SYNTONIC / 4))


def test_temperament_offsets_are_relative_to_a():
    tuning = Tuning(440.0, "meantone4")
    c_cents = TEMPERAMENTS["meantone4"][0]
    assert tuning.key_cents(69) == 0.0
    assert tuning.key_frequency(60) == pytest.approx(
        440 * 2 ** (-9 / 12) * 2 ** (c_cents / 1200), rel=1e-9)


def test_mutation_is_a_pure_multiple_of_the_tempered_key():
    tuning = Tuning(432.0, "werckmeister3")
    assert tuning.pipe_frequency(60, Fraction(8, 3)) == pytest.approx(
        3 * tuning.key_frequency(60), rel=1e-12)


@pytest.mark.parametrize("footage", [None, Fraction(0), Fraction(-4)])
def test_missing_footage_is_eight_foot(footage):
    assert Tuning().pipe_frequency(60, footage) == Tuning().key_frequency(60)


def test_original_equals_equal_for_synth_pipes():
    for note in range(128):
        assert (Tuning(440.0, "original").key_frequency(note)
                == Tuning().key_frequency(note))


@pytest.mark.parametrize("kwargs", [
    {"a4": 379.9}, {"a4": 480.1}, {"a4": math.nan}, {"a4": math.inf},
    {"temperament": "x"},
])
def test_invalid_tuning_raises(kwargs):
    with pytest.raises(ValueError):
        Tuning(**kwargs)


def test_frequency_module_delegates():
    assert EQUAL_440 == Tuning()
    assert pipe_frequency(60, None) == Tuning().key_frequency(60)
    tuning = Tuning(415.0, "vallotti")
    assert (pipe_frequency(61, Fraction(4), tuning)
            == tuning.pipe_frequency(61, Fraction(4)))
