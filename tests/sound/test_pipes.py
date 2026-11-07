from fractions import Fraction

import numpy as np
import pytest

from organizer.models.voice_types import VoiceType
from sound.pipes import (
    PIPE_CLASSES, TABLE_SIZE, FlueFlutePipe, FluePrincipalPipe, FlueStringPipe,
    MixturePipe, ReedPipe,
)

SR = 48000
ALL = [FlueFlutePipe, FluePrincipalPipe, FlueStringPipe, ReedPipe, MixturePipe]


def spectrum(table):
    return np.abs(np.fft.rfft(table)) / (len(table) / 2)


@pytest.mark.parametrize("cls", ALL)
def test_basic_table(cls):
    pipe = cls(69, Fraction(8), SR)
    table = pipe.make_sound()
    assert pipe.audible
    assert table.dtype == np.float32
    assert len(table) == TABLE_SIZE
    assert np.all(np.isfinite(table))
    assert np.abs(table).max() <= 1.0
    assert int(np.argmax(spectrum(table)[1:])) + 1 == 1 or cls is MixturePipe


def test_saw_partial_two_is_half():
    s = spectrum(FluePrincipalPipe(69, Fraction(8), SR).make_sound())
    assert s[2] / s[1] == pytest.approx(0.5, rel=0.02)


def test_square_has_no_even_partials():
    s = spectrum(ReedPipe(69, Fraction(8), SR).make_sound())
    assert s[2] < 0.01 * s[1]


def test_mixture_partials():
    s = spectrum(MixturePipe(69, Fraction(8), SR).make_sound())
    assert s[1] > 0.1 and s[2] > 0.1 and s[3] > 0.1


def test_inaudible_is_empty():
    pipe = FluePrincipalPipe(127, Fraction(1, 2), SR)
    table = pipe.make_sound()
    assert not pipe.audible
    assert table.dtype == np.float32 and table.size == 0


def test_lowest_pipe_finite():
    table = FluePrincipalPipe(0, Fraction(32), SR).make_sound()
    assert np.all(np.isfinite(table))


def test_high_saw_band_limited():
    pipe = FluePrincipalPipe(100, Fraction(8), SR)
    s = spectrum(pipe.make_sound())
    limit = int(0.5 * SR / pipe.frequency)
    assert s[limit + 1:].max() < 1e-6
    assert s[limit] > 1e-3


def test_registry_covers_voice_types():
    for voice_type in VoiceType:
        assert voice_type.value in PIPE_CLASSES
