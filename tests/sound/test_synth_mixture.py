from fractions import Fraction

import pytest

from sound.synth.mixture import (LADDER, MIN_INDEX, MIX_TOP_HZ, base_index, composition,
                                 default_choruses, rank_gains)

FOOTAGES = [Fraction(4), Fraction(2), Fraction(4, 3), Fraction(1), Fraction(2, 3)]


def test_iv_two_foot_composition_and_break():
    assert composition(36, Fraction(2), 4) == (4, 5, 6, 8)
    assert composition(77, Fraction(2), 4) == (4, 5, 6, 8)
    assert composition(78, Fraction(2), 4) == (3, 4, 5, 6)


def test_six_rank_mixture_with_the_tierce():
    assert composition(36, Fraction(8, 3), 6) == (3, 4, 5, 6, 8, 12)  # 2 2/3, 2, 1 3/5, 1 1/3, 1, 2/3


def test_breaks_only_on_c_and_f_sharp():
    for footage in FOOTAGES:
        for c in range(2, 7):
            for n in range(1, 128):
                if composition(n, footage, c) != composition(n - 1, footage, c):
                    assert n % 6 == 0, (footage, c, n)


def test_never_contains_eight_foot():
    for footage in FOOTAGES + [None]:
        for c in range(2, 7):
            for n in range(128):
                assert 1 not in composition(n, footage, c)


def test_top_rank_respects_the_limit_until_the_floor():
    for footage in FOOTAGES:
        for c in range(2, 7):
            for n in range(128):
                comp = composition(n, footage, c)
                start = LADDER.index(comp[0])
                b = n - n % 6
                f = 440.0 * 2.0 ** ((b - 69) / 12.0)
                assert f * comp[-1] <= MIX_TOP_HZ or start == MIN_INDEX


def test_rank_gains_are_power_normalised_and_falling():
    g = rank_gains((4, 6, 8, 12))
    assert sum(x * x for x in g) == pytest.approx(1.0)
    assert list(g) == sorted(g, reverse=True)


def test_default_choruses():
    assert default_choruses(Fraction(2)) == 4
    assert default_choruses(None) == 4
    assert default_choruses(Fraction(1)) == 3
    assert base_index(None) == 3
