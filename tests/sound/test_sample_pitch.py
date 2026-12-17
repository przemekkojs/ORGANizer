import math
import subprocess
import sys

import pytest

from sound.sample_pitch import (MISMATCH_CENTS, SAMPLER_GAIN_DB, layer_gain, playback_rate,
                                retune_cents)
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


SRC = SourceTuning(444.74, (0.0,) * 12, "measured", None, 10)
A4_CENTS = 1200 * math.log2(444.74 / 440)


def _hz(note, cents=0.0, a4_cents=A4_CENTS):
    return 440.0 * 2 ** ((note - 69) / 12) * 2 ** ((a4_cents + cents) / 1200)


def _retune(note, cents, src=SRC, a4_cents=A4_CENTS):
    nominal = 440.0 * 2 ** ((note - 69) / 12)
    return retune_cents(note, nominal, _hz(note, cents, a4_cents), src)


def test_natural_deviation_is_kept():
    assert _retune(56, 35.0) == 0.0 and _retune(56, -35.0) == 0.0


def test_mismatch_is_corrected_fully():
    assert _retune(56, -83.0) == pytest.approx(83.0, abs=1e-6)  # G#2 recorded as G2
    assert _retune(60, -380.0) == pytest.approx(380.0, abs=1e-6)
    assert _retune(60, 120.0) == pytest.approx(-120.0, abs=1e-6)


def test_threshold_is_inclusive_at_50_cents():
    assert MISMATCH_CENTS == 50.0
    assert _retune(60, 49.9) == 0.0
    assert _retune(60, 50.1) == pytest.approx(-50.1, abs=1e-6)


def test_source_a4_and_temperament_are_removed_first():
    offsets = tuple(12.0 if i == 0 else 0.0 for i in range(12))
    src = SourceTuning(444.74, offsets, "measured", None, 10)
    assert _retune(60, 12.0, src) == 0.0  # C carries +12 cents of temperament
    assert _retune(60, 12.0 - 80.0, src) == pytest.approx(80.0, abs=1e-6)


def test_unknown_source_tuning_is_not_retuned():
    unknown = SourceTuning(440.0, (0.0,) * 12, "unknown", None, 0)
    assert retune_cents(60, 261.63, 261.63 * 2 ** (-300 / 1200), unknown) == 0.0


def test_missing_data_gives_no_retune():
    assert retune_cents(60, 261.63, None, SRC) == 0.0
    assert retune_cents(60, None, 200.0, SRC) == 0.0
    assert retune_cents(None, 261.63, 200.0, SRC) == 0.0
