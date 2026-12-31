"""The synthetic percussion and the Zimbelstern."""
import weakref

import numpy as np
import pytest

from sound import synth_part
from sound.percussion import make_percussion
from sound.sources import PcmData
from sound.tuning import EQUAL_440, Tuning

RATE = 48000
ZIMBELSTERN, ORAGE, GLOCKEN, CELESTA, XYLOPHONE, GRANCASSA, BELLS = range(261, 268)


def data(voice_id, note, tuning=EQUAL_440, rate=RATE) -> PcmData:
    pipe = make_percussion(voice_id, rate, tuning).pipe(note)
    assert pipe.audible
    (layer,) = pipe.layers()
    assert layer.rate == 1.0 and layer.source_key[1] == voice_id
    return layer.build()


def spectrum(samples):
    power = np.abs(np.fft.rfft(samples, 1 << 20)) ** 2
    return np.fft.rfftfreq(1 << 20, 1 / RATE), power


def strongest(samples) -> float:
    freqs, power = spectrum(samples)
    return float(freqs[np.argmax(power)])


def seconds_to_fall(samples, db) -> float:
    """When the 10 ms peak envelope last is within ``db`` of its maximum."""
    size = RATE // 100
    envelope = np.abs(samples[:len(samples) // size * size]).reshape(-1, size).max(axis=1)
    above = np.flatnonzero(envelope >= envelope.max() * 10 ** (-db / 20))
    return (above[-1] + 1) / 100


@pytest.mark.parametrize("voice_id, octaves", [(GLOCKEN, 1), (CELESTA, 1),
                                               (XYLOPHONE, 1), (BELLS, 0)])
def test_strongest_partial_is_the_note(voice_id, octaves):
    wanted = EQUAL_440.key_frequency(60) * 2 ** octaves
    assert strongest(data(voice_id, 60).samples) == pytest.approx(wanted, rel=0.01)


def test_the_tuning_is_followed():
    tuning = Tuning(415.0, "equal")
    assert strongest(data(GLOCKEN, 69, tuning).samples) == pytest.approx(830.0, rel=0.01)


@pytest.mark.parametrize("note", [48, 60, 84])
def test_xylophone_is_short_and_glocken_rings(note):
    assert seconds_to_fall(data(XYLOPHONE, note).samples, 40) < 1.5
    assert seconds_to_fall(data(GLOCKEN, note).samples, 40) > 1.5


def test_grancassa_is_low():
    freqs, power = spectrum(data(GRANCASSA, 36).samples)
    assert power[freqs < 200].sum() > 0.8 * power.sum()


@pytest.mark.parametrize("voice_id, note", [
    (ZIMBELSTERN, 60), (GLOCKEN, 48), (GLOCKEN, 84), (CELESTA, 36), (CELESTA, 96),
    (XYLOPHONE, 48), (XYLOPHONE, 84), (GRANCASSA, 36), (BELLS, 48), (BELLS, 79)])
def test_buffers_are_finite_within_one_and_start_from_silence(voice_id, note):
    samples = data(voice_id, note).samples
    assert samples.dtype == np.float32 and samples.ndim == 1
    assert np.isfinite(samples).all()
    assert 0.5 < np.abs(samples).max() <= 1.0
    if voice_id != ZIMBELSTERN:
        assert abs(samples[0]) < 0.01 and abs(samples[-1]) < 0.01


def test_zimbelstern_is_a_seamless_loop():
    made = data(ZIMBELSTERN, 60)
    samples = made.samples
    assert made.loop and made.release_ms is not None
    assert len(samples) >= 6 * made.sample_rate
    inner = np.abs(np.diff(samples)).max()
    assert abs(float(samples[0]) - float(samples[-1])) <= inner
    # It goes on ringing across the seam and all through.
    second = samples[:len(samples) // RATE * RATE].reshape(-1, RATE)
    assert (np.abs(second).max(axis=1) > 0.1).all()
    edge = np.concatenate([samples[-480:], samples[:480]])
    assert np.abs(edge).max() > 0.001


def test_only_celesta_is_damped():
    assert data(CELESTA, 60).release_ms is not None
    for voice_id in (GLOCKEN, XYLOPHONE, BELLS):
        assert data(voice_id, 60).release_ms is None
        assert not data(voice_id, 60).loop
    assert data(GRANCASSA, 36).release_ms is None


def test_buffers_are_deterministic_and_made_at_the_given_rate():
    for voice_id in (ZIMBELSTERN, GLOCKEN, GRANCASSA):
        assert np.array_equal(data(voice_id, 60).samples, data(voice_id, 60).samples)
    voice = make_percussion(GLOCKEN, RATE, EQUAL_440)
    first = voice.pipe(60)
    assert voice.pipe(60) is first
    voice.set_sample_rate(44100)
    assert voice.pipe(60).layers()[0].build().sample_rate == 44100
    voice.set_tuning(Tuning(415.0, "equal"))
    assert voice.pipe(69).frequency == pytest.approx(830.0)


def test_the_synth_entry_builds_percussion_for_the_accessories_only():
    make = synth_part.make_voice
    for voice_id in (ZIMBELSTERN, GLOCKEN, CELESTA, XYLOPHONE, GRANCASSA, BELLS):
        voice = make(voice_id, "x", "flute", 4, RATE, tuning=EQUAL_440, synth={})
        assert not hasattr(voice, "synth") and voice.name == "x"
    for voice_id in (1, 257, ORAGE):
        voice = make(voice_id, "x", "flute", 4, RATE, tuning=EQUAL_440, synth={})
        assert hasattr(voice, "synth")


def test_a_pipe_keeps_no_copy_of_its_uploaded_buffer():
    (layer,) = make_percussion(GLOCKEN, RATE, EQUAL_440).pipe(60).layers()
    kept = weakref.ref(layer.build().samples)
    assert kept() is None
