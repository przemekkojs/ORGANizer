import subprocess
import sys

import pytest

from sound.sample_pitch import SAMPLER_GAIN_DB, layer_gain, playback_rate
from sound.tuning import Tuning
from voicelib.pitch import SourceTuning

EQ440 = SourceTuning(440.0, (0.0,) * 12, "measured", None, 100)


def test_same_tuning_is_the_sample_rate_ratio():
    assert playback_rate(69, 48000, 44100, EQ440, Tuning()) == pytest.approx(48000 / 44100, rel=1e-12)


def test_a_shift_only():
    src = SourceTuning(415.0, (0.0,) * 12, "file", None, 1)
    assert playback_rate(69, 48000, 48000, src, Tuning(440.0)) == pytest.approx(440 / 415, rel=1e-12)


def test_temperament_correction_uses_the_sounding_pitch_class():
    target = Tuning(440.0, "meantone4")
    want = 2 ** (target.key_cents(64) / 1200)
    assert playback_rate(64, 48000, 48000, EQ440, target) == pytest.approx(want, rel=1e-12)
    assert want != 1.0


def test_mutation_uses_its_sounding_note_not_the_key():
    target = Tuning(440.0, "werckmeister3")
    a = playback_rate(67, 48000, 48000, EQ440, target)
    b = playback_rate(60, 48000, 48000, EQ440, target)
    assert a != b


def test_original_keeps_the_source_temperament():
    offsets = (10.0, -5.0, 3.0, 0.0, 7.0, -2.0, 4.0, 1.0, -8.0, 0.0, 6.0, 2.0)
    src = SourceTuning(390.0, offsets, "file", "meantone", 10)
    assert playback_rate(64, 48000, 48000, src, Tuning(440.0, "original")) == pytest.approx(440 / 390, rel=1e-12)


def test_cents_and_unknown_source():
    base = playback_rate(60, 48000, 48000, EQ440, Tuning())
    assert playback_rate(60, 48000, 48000, EQ440, Tuning(), cents=100.0) == pytest.approx(
        base * 2 ** (100 / 1200), rel=1e-12)
    unknown = SourceTuning(440.0, (0.0,) * 12, "unknown", None, 0)
    assert playback_rate(64, 48000, 44100, unknown, Tuning(460.0, "meantone4")) == pytest.approx(
        48000 / 44100, rel=1e-12)
    assert playback_rate(64, 48000, 44100, unknown, Tuning(), cents=1200.0) == pytest.approx(
        2 * 48000 / 44100, rel=1e-12)


def test_unpitched_layer_shifts_only_a():
    target = Tuning(450.0, "meantone4")
    assert playback_rate(None, 48000, 48000, EQ440, target) == pytest.approx(450 / 440, rel=1e-12)


def test_celeste_deviation_survives():
    import inspect
    assert "pitch_hz" not in inspect.signature(playback_rate).parameters


def test_layer_gain():
    assert layer_gain(-5.0, 2.0) == pytest.approx(10 ** ((-5 + 2 + SAMPLER_GAIN_DB) / 20))
    assert SAMPLER_GAIN_DB == -12.0


def test_module_is_numpy_free():
    code = "import sys, sound.sample_pitch; sys.exit(1 if 'numpy' in sys.modules else 0)"
    assert subprocess.run([sys.executable, "-c", code]).returncode == 0
