import numpy as np
import pytest

from sound.core import SoundEngineCore
from sound.native import load_native
from sound.protocol import DrawnState, FullSync, KeyboardsChanged, SettingsChanged
from sound.treble import response_db
from tests.sound.fakes import MixerFactory
from tests.sound.test_native_engine import additive_table

SYNC = dict(voices=(), keyboards=KeyboardsChanged(()), drawn=DrawnState(frozenset()))


def test_response_shape():
    assert response_db(200, 3000, 12, 48000) == pytest.approx(0.0, abs=0.5)
    assert response_db(3000, 3000, 12, 48000) == pytest.approx(-6.0, abs=0.7)
    assert response_db(16000, 3000, 12, 48000) == pytest.approx(-12.0, abs=1.5)
    assert response_db(16000, 3000, 0, 48000) == 0.0


def test_filter_off_in_sampler_mode_and_kept_by_a_new_mixer():
    factory = MixerFactory()
    core = SoundEngineCore(factory)
    core.handle(SettingsChanged(48000, 2048, 0.8, treble_cut_db=6.0))
    assert factory.mixer.treble == (3000.0, 6.0)
    core.handle(FullSync(mode="sampler", **SYNC))
    assert factory.mixer.treble == (3000.0, 0.0)
    core.handle(FullSync(mode="synth", **SYNC))
    assert factory.mixer.treble == (3000.0, 6.0)
    core.handle(SettingsChanged(44100, 2048, 0.8, treble_hz=5000, treble_cut_db=9.0))
    assert factory.mixer.treble == (5000.0, 9.0)


@pytest.mark.parametrize("freq", [500.0, 3000.0, 10000.0])
def test_response_matches_the_engine(freq):
    native = load_native()
    sr = 48000

    def rms(cut):
        engine = native.Engine(sr, 16)
        engine.set_treble(3000.0, cut)
        source = engine.add_table(additive_table({1: 1.0}))
        engine.start(1, source, 0, freq / sr, 0.05)
        out = np.zeros((sr, 2), dtype=np.float32)
        for start in range(0, sr, 512):
            engine.render(out[start:start + 512])
        return float(np.sqrt(np.mean(out[sr // 2:, 0] ** 2)))

    measured = 20 * np.log10(rms(12.0) / rms(0.0))
    assert measured == pytest.approx(response_db(freq, 3000, 12, sr), abs=0.5)
