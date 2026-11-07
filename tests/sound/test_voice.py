from fractions import Fraction

import pytest

from sound.pipes import MixturePipe, FluePrincipalPipe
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
    assert isinstance(Voice(1, "M", "mixture", None, 44100).pipe(60), MixturePipe)
    assert isinstance(Voice(1, "X", "bogus", Fraction(8), 44100).pipe(60), FluePrincipalPipe)
