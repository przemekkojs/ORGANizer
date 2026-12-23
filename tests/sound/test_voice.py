from fractions import Fraction

import pytest

from sound.voice import Voice


def test_frequency_by_footage():
    v = Voice(1, "P", "principal", Fraction(8), 44100)
    assert v.pipe(60).frequency == pytest.approx(261.63, abs=0.01)
    v.update(footage=Fraction(4))
    assert v.pipe(60).frequency == pytest.approx(523.25, abs=0.02)


def test_make_pipes_and_cache():
    v = Voice(1, "P", "principal", Fraction(8), 44100)
    pipes = v.make_pipes()
    assert len(pipes) == 128
    assert all(p.note == n for n, p in pipes.items())
    a = v.pipe(60)
    assert v.pipe(60) is a
    v.update(footage=Fraction(4))
    assert v.pipe(60) is not a
    b = v.pipe(60)
    v.set_sample_rate(48000)
    assert v.pipe(60) is not b


def test_types():
    mix = Voice(1, "M", "mixture", None, 44100).pipe(60)
    assert len(mix.ranks) == 4  # default IV
    assert len(Voice(1, "P", "principal", Fraction(8), 44100).pipe(60).ranks) == 1
    assert len(Voice(1, "X", "bogus", Fraction(8), 44100).pipe(60).ranks) == 1  # plays as principal


def test_set_synth_reports_chorus_changes_only_for_mixtures():
    mix = Voice(1, "M", "mixture", Fraction(2), 44100)
    a = mix.pipe(48)
    assert mix.set_synth({"brightness": 0.9}) is False
    assert mix.pipe(48) is a  # live parameters keep the pipes
    assert mix.set_synth({"choruses": 5}) is True
    assert len(mix.pipe(48).ranks) == 5
    p = Voice(2, "P", "principal", Fraction(8), 44100)
    assert p.set_synth({"choruses": 5}) is False


@pytest.mark.parametrize("name", ["detune_cents", "quint", "nasal"])
def test_timbre_params_rebuild_pipes(name):
    v = Voice(1, "P", "principal", Fraction(8), 48000)
    first = v.pipe(60)
    assert v.set_synth({name: 0.5}) is True and v.pipe(60) is not first
    assert v.set_synth({}) is True


def test_set_correction_rebuilds_the_pipes_only_when_it_changes():
    correction = tuple((1.0,) * 32 for _ in range(6))
    v = Voice(1, "P", "principal", Fraction(8), 48000)
    plain = v.pipe(60)
    assert v.set_correction(correction) is True
    fitted = v.pipe(60)
    assert fitted is not plain
    assert v.set_correction(correction) is False
    assert v.pipe(60) is fitted
    assert v.set_correction(None) is True
    assert v.pipe(60) is not fitted
