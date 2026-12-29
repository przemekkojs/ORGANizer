"""``Engine.add_pcm`` and fixed voices in the built engine (skipped without a build)."""
import numpy as np
import pytest

from sound.native_mixer import NativeMixer
from sound.sources import Layer, PcmData

RATE = 48000


def buffer(length=4800, value=0.5):
    return np.full(length, value, dtype=np.float32)


def render(engine, frames):
    out = np.zeros((frames, 2), np.float32)
    engine.render(out)
    return out[:, 0]


def test_a_full_voice_limit_still_takes_a_fixed_voice(native):
    engine = native.Engine(RATE, 16, seed=1)
    try:
        for voice in range(native.MAX_VOICES):
            engine.add_pcm(buffer(4), RATE, False, None, voice)
        assert engine.add_pcm(buffer(4), RATE, False, None, 261) >= 0
    finally:
        engine.close()


@pytest.mark.parametrize("samples", [
    np.zeros(0, np.float32),
    np.array([0.0, np.nan], np.float32),
    np.array([np.inf], np.float32),
    np.zeros((4, 2), np.float32),
    np.zeros(4, np.float64),
])
def test_bad_samples_are_refused(native, samples):
    engine = native.Engine(RATE, 16, seed=1)
    try:
        with pytest.raises(ValueError):
            engine.add_pcm(samples, RATE, False, None, 261)
    finally:
        engine.close()


@pytest.mark.parametrize("rate, loop, release_ms", [
    (0.0, False, None), (float("nan"), False, None), (RATE, True, None),
    (RATE, False, -1.0), (RATE, False, float("inf"))])
def test_bad_arguments_are_refused(native, rate, loop, release_ms):
    engine = native.Engine(RATE, 16, seed=1)
    try:
        with pytest.raises(ValueError):
            engine.add_pcm(buffer(), rate, loop, release_ms, 261)
    finally:
        engine.close()


def test_the_mixer_uploads_a_pcm_layer_once(native):
    class Pipe:
        audible = True

        def layers(self):
            data = PcmData(buffer(48000), RATE, True, 10.0, 261)
            return [Layer(("pcm", 261, 60), lambda: data, 1.0)]

    engine = native.Engine(RATE, 16, seed=1)
    try:
        mixer = NativeMixer(engine, RATE, 16)
        mixer.note_on(("floating", 261, 60), Pipe(), gain=0.5)
        assert np.abs(render(engine, 2000)).max() > 0.1
        mixer.note_off(("floating", 261, 60))
        mixer.note_on(("floating", 261, 60), Pipe(), gain=0.5)
        render(engine, 2000)
        assert engine.stats().sources == 1
    finally:
        engine.close()
