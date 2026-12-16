from fractions import Fraction

import numpy as np
import pytest

from organizer.models.voice_types import VoiceType
from sound.pipes import (
    PIPE_CLASSES, TABLE_SIZE, FlueFlutePipe, FluePrincipalPipe, FlueStringPipe,
    MixturePipe, ReedPipe,
)
from sound.voice import Voice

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


def _direct_sum(harmonics):
    """The original per-harmonic ``np.sin`` sum, normalised to peak 0.9."""
    phase = 2.0 * np.pi * np.arange(TABLE_SIZE) / TABLE_SIZE
    table = np.zeros(TABLE_SIZE)
    for n, a in harmonics.items():
        table += a * np.sin(n * phase)
    return (table * (0.9 / np.abs(table).max())).astype(np.float32)


@pytest.mark.parametrize("cls", ALL)
@pytest.mark.parametrize("note,footage", [(36, Fraction(16)), (36, Fraction(8)),
                                          (60, Fraction(8)), (96, Fraction(2))])
def test_table_matches_direct_harmonic_sum(cls, note, footage):
    pipe = cls(note, footage, SR)
    expected = _direct_sum(pipe._harmonics())
    assert np.allclose(pipe.make_sound(), expected, atol=1e-5)


def test_low_principal_table_is_fast():
    import time

    pipe = FluePrincipalPipe(0, Fraction(32), SR)  # the most harmonics
    pipe.make_sound()
    start = time.perf_counter()
    for _ in range(10):
        pipe.make_sound()
    # The direct sum took ~13 ms per table; the buffer at 48 kHz is ~10 ms.
    assert (time.perf_counter() - start) / 10 < 0.002


def test_layers_describe_one_table_at_the_pipe_frequency():
    pipe = FluePrincipalPipe(60, Fraction(8), SR, voice_id=3)
    (layer,) = pipe.layers()
    assert layer.source_key == ("table", 3, 60, pipe)
    assert layer.rate == pipe.frequency / SR
    assert (layer.gain, layer.pan) == (1.0, 0.0)
    data = layer.build()
    assert (data.attack_ms, data.release_ms) == (8.0, 60.0)
    assert np.array_equal(data.table, pipe.make_sound())
    assert FluePrincipalPipe(60, Fraction(8), SR).layers()[0].source_key[1] is None
    assert Voice(5, "P", "principal", Fraction(8), SR).pipe(61).voice_id == 5


def test_registry_covers_voice_types():
    for voice_type in VoiceType:
        assert voice_type.value in PIPE_CLASSES
