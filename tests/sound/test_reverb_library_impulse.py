import numpy as np
import pytest

from sound.protocol import ReverbChanged, SamplerConfig, SettingsChanged
from sound.core import SoundEngineCore
from sound.reverb.library_impulse import load_library_impulse
from sound.reverb.resolve import default_resolver
from tests.sound.fakes import MixerFactory
from tests.voicelib.builders import write_wav
from voicelib.reverbs import ReverbLibrary


def decaying(seconds, rate, seed=1):
    n = int(seconds * rate)
    rng = np.random.default_rng(seed)
    return rng.standard_normal(n) * np.exp(-6.9 * np.arange(n) / n) * 0.3


def add(tmp_path, name, data, rate=44100, channels=1, bits=24):
    path = write_wav(tmp_path / f"{name}.wav", np.asarray(data).reshape(-1).tolist(),
                     sample_rate=rate, channels=channels, bits=bits)
    return ReverbLibrary(tmp_path / "lib").import_wav(path, name)


def test_stereo_impulse_is_resampled_normalised_and_float32(tmp_path):
    x = decaying(1.0, 44100)
    add(tmp_path, "hall", np.stack([x, x[::-1] * 0.5], axis=1), channels=2)
    left, right = load_library_impulse(tmp_path / "lib", "hall", 48000)
    assert left.dtype == right.dtype == np.float32
    assert abs(len(left) - 48000) < 600  # the quiet tail may be trimmed
    energy = np.sqrt((np.sum(left.astype(np.float64) ** 2) + np.sum(right.astype(np.float64) ** 2)) / 2)
    assert energy == pytest.approx(1.0, rel=1e-3)
    assert not np.array_equal(left, right)


def test_mono_impulse_feeds_both_channels(tmp_path):
    add(tmp_path, "mono", decaying(0.5, 48000))
    left, right = load_library_impulse(tmp_path / "lib", "mono", 48000)
    assert np.array_equal(left, right)


def test_long_impulse_is_cut_at_ten_seconds(tmp_path):
    add(tmp_path, "long", decaying(12.0, 8000, seed=3) + 0.05, rate=8000)
    left, _ = load_library_impulse(tmp_path / "lib", "long", 48000)
    assert len(left) == 10 * 48000


def test_silent_tail_is_trimmed(tmp_path):
    x = np.concatenate([decaying(0.2, 48000), np.zeros(48000 * 3)])
    add(tmp_path, "tail", x, rate=48000)
    left, _ = load_library_impulse(tmp_path / "lib", "tail", 48000)
    assert len(left) < 48000 * 0.3


def test_missing_odd_or_silent_reverbs_give_none(tmp_path):
    add(tmp_path, "silent", np.zeros(4800))
    for reverb_id in ("silent", "nope", "../silent", ""):
        assert load_library_impulse(tmp_path / "lib", reverb_id, 48000) is None


def test_corrupt_file_gives_none(tmp_path):
    reverb = add(tmp_path, "bad", decaying(0.2, 48000))
    reverb.path.write_bytes(b"RIFFjunk")
    assert load_library_impulse(tmp_path / "lib", "bad", 48000) is None


def test_default_resolver_dispatches(tmp_path):
    add(tmp_path, "hall", decaying(0.3, 48000))
    assert default_resolver("builtin:small", 48000, None) is not None
    assert default_resolver("library:hall", 48000, tmp_path / "lib") is not None
    assert default_resolver("library:hall", 48000, None) is None
    assert default_resolver("bogus", 48000, tmp_path / "lib") is None


def test_core_plays_a_library_room_and_follows_the_folder(tmp_path):
    add(tmp_path, "hall", decaying(0.3, 48000))
    factory = MixerFactory()
    core = SoundEngineCore(factory)
    core.handle(SettingsChanged(48000, 512, 1.0))
    core.handle(ReverbChanged("library:hall", 100, 35))
    assert not any(c[0] == "set_reverb" for c in factory.mixer.calls)  # no folder yet
    core.handle(SamplerConfig(str(tmp_path / "lib"), 16, 75))
    sets = [c for c in factory.mixer.calls if c[0] == "set_reverb"]
    assert len(sets) == 1 and sets[0][1] == sets[0][2] > 1000
