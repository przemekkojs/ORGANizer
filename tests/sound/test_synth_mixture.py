from fractions import Fraction

import pytest

from sound.synth.mixture import (BREAKS, LADDER, MIN_INDEX, MIX_TOP_HZ, base_index, composition,
                                 default_choruses, rank_gains)

@pytest.fixture(autouse=True)
def _formula(monkeypatch):
    from sound.synth import mixture
    monkeypatch.setattr(mixture, "BREAKS", {})


FOOTAGES = [Fraction(4), Fraction(2), Fraction(4, 3), Fraction(1), Fraction(2, 3)]


def test_iv_two_foot_composition_and_break():
    assert composition(36, Fraction(2), 4) == (4, 6, 8, 12)
    assert composition(54, Fraction(2), 4) == (4, 6, 8, 12)
    assert composition(60, Fraction(2), 4) == (3, 4, 6, 8)  # breaks back at c4 with MIX_TOP_HZ 2534
    assert composition(66, Fraction(2), 4) == (2, 3, 4, 6)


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


TABLE = {(3, 4): ((36, (4, 6, 8, 12)), (48, (3, 4, 6, 8)), (60, (2, 3, 4, 6)))}


def test_breaks_table_used(monkeypatch):
    from sound.synth import mixture
    monkeypatch.setattr(mixture, "BREAKS", TABLE)
    got = {n: mixture.composition(n, Fraction(2), 4) for n in (20, 36, 47, 48, 59, 60, 90)}
    assert got[20] == got[36] == got[47] == (4, 6, 8, 12)
    assert got[48] == got[59] == (3, 4, 6, 8)
    assert got[60] == got[90] == (2, 3, 4, 6)


def test_breaks_ignored_for_other_chorus_count_or_footage(monkeypatch):
    from sound.synth import mixture
    monkeypatch.setattr(mixture, "BREAKS", TABLE)
    assert len(mixture.composition(48, Fraction(2), 3)) == 3
    assert mixture.composition(48, Fraction(2), 3) != (3, 4, 6, 8)
    monkeypatch.setattr(mixture, "BREAKS", {})
    formula = {f: mixture.composition(48, f, 4) for f in (Fraction(4), Fraction(4, 3), Fraction(1))}
    monkeypatch.setattr(mixture, "BREAKS", TABLE)
    for f, want in formula.items():  # the 2' table does not apply to other footages
        assert mixture.composition(48, f, 4) == want


def test_none_footage_uses_the_default_two_foot_table(monkeypatch):
    from sound.synth import mixture
    monkeypatch.setattr(mixture, "BREAKS", TABLE)
    assert mixture.composition(48, None, 4) == (3, 4, 6, 8)


def test_empty_breaks_keeps_formula(monkeypatch):
    from sound.synth import mixture
    monkeypatch.setattr(mixture, "BREAKS", {})
    assert mixture.composition(36, Fraction(2), 4) == (4, 6, 8, 12)


def test_recorded_mixture_breaks_to_a_fifth_and_a_third_rank_in_the_treble(monkeypatch):
    """The recording plays 5 1/3' (harmonic 1.5 of 8') from F#5 up, which the rank ladder lacks."""
    monkeypatch.setattr("sound.synth.mixture.BREAKS", BREAKS)  # the autouse fixture empties it
    assert composition(77, Fraction(2), 4) == (2, 3, 4, 6)
    assert composition(78, Fraction(2), 4) == (1.5, 2, 3, 4)
    assert composition(83, Fraction(2), 4) == (1.5, 2, 3, 4)
    assert composition(84, Fraction(2), 4) == (1, 1.5, 2, 3)


def _feet(note, ranks, repeats=True):
    from sound.synth import mixture
    return [f for _t, f in mixture.sounding(note, ranks, repeats)]


def test_default_ranks_climb_the_ladder_from_the_stop_footage():
    from sound.synth import mixture
    ranks = mixture.default_ranks("Mixtur 4 fach", Fraction(2), 4)
    assert [f for _t, f in ranks] == ["2", "1 1/3", "1", "2/3"]
    assert {t for t, _f in ranks} == {"principal"}
    assert len(mixture.default_ranks("Mixtur 8 fach", Fraction(1, 2), 8)) == 8


def test_cornett_and_sesquialtera_have_a_tierce():
    from sound.synth import mixture
    cornett = mixture.default_ranks("Cornett", Fraction(8, 3), None)
    assert cornett == (("flute", "8"), ("principal", "4"), ("flute", "2 2/3"),
                       ("flute", "2"), ("flute", "1 3/5"))
    assert mixture.default_ranks("Cornett 3 fach", None, 3) == cornett[2:]
    assert mixture.default_ranks("Sesquialtera 2 fach", Fraction(8, 3), 2) == (
        ("principal", "2 2/3"), ("principal", "1 3/5"))
    assert not mixture.default_repeats("Cornett 4 fach")
    assert mixture.default_repeats("Mixtur")


def test_breaks_keep_every_pipe_within_the_limit():
    from sound.synth import mixture
    ranks = mixture.default_ranks("Mixtur", Fraction(2), 4)
    assert _feet(76, ranks) == ["2", "1 1/3", "1", "2/3"]
    assert _feet(77, ranks) == ["2 2/3", "2", "1 1/3", "1"]
    assert _feet(85, ranks) == ["4", "2 2/3", "2", "1 1/3"]
    assert _feet(89, ranks) == ["5 1/3", "4", "2 2/3", "2"]
    assert _feet(96, ranks, False) == ["2", "1 1/3", "1", "2/3"]


def test_a_tierce_drops_an_octave_alone():
    got = _feet(96, (("principal", "2 2/3"), ("principal", "1 3/5")))
    assert got == ["3 1/5", "2 2/3"]


def test_the_highest_ranks_terminate():
    got = _feet(96, (("principal", "1/4"),) * 2)
    assert got == ["2 2/3", "2"]


def test_a_cornett_pipe_has_five_ranks_with_a_tierce():
    from sound.synth import mixture
    from sound.synth.pipe import SynthPipe
    from sound.tuning import EQUAL_440
    ranks = mixture.default_ranks("Cornett", None, None)
    pipe = SynthPipe(5, "mixture", None, 60, EQUAL_440, 48000, 4,
                     ranks=ranks, repeats=False)
    key = EQUAL_440.key_frequency(60)
    assert len(pipe.layers()) == 5
    assert pipe.ranks[-1][1] == pytest.approx(key * 5)
    twice = SynthPipe(5, "mixture", None, 60, EQUAL_440, 48000, 4,
                      ranks=(("flute", "2"), ("flute", "2")))
    assert len({layer.source_key for layer in twice.layers()}) == 2


def test_voice_rebuilds_for_new_ranks_and_follows_its_name():
    from sound.voice import Voice
    voice = Voice(1, "Mixtur 3 fach", "mixture", Fraction(2), 48000, synth={"choruses": 3})
    assert len(voice.pipe(48).ranks) == 3
    assert voice.set_ranks("Cornett", (), None)
    assert len(voice.pipe(48).ranks) == 3  # the voice still asks for three
    assert voice.set_ranks("Cornett", (("flute", "2"),), None)
    assert len(voice.pipe(48).ranks) == 1
    flute = Voice(2, "Flute", "flute", Fraction(8), 48000)
    assert not flute.set_ranks("Flute", (("flute", "2"),), True)
