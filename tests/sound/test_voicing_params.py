import json
from pathlib import Path

import pytest

from sound.synth.voicing import PITCH_TILT_PER_OCTAVE, VOICINGS, SpectrumParams, make_spectrum, pitch_tilt, voicing_for

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "voicing_spectra.json").read_text())


@pytest.mark.parametrize("voice_type", sorted(VOICINGS))
def test_default_spectra_unchanged(voice_type):
    for f0, values in FIXTURE["spectra"][voice_type].items():
        v = voicing_for(voice_type)
        for n, want in enumerate(values, start=1):
            assert v.spectrum(n, float(f0)) == pytest.approx(want, rel=1e-12)


def test_pitch_tilt_per_type():
    assert pitch_tilt(8, 1046.5, 0.0) == 1.0
    for f0, values in FIXTURE["tilt"].items():
        for n, want in enumerate(values, start=1):
            assert pitch_tilt(n, float(f0), PITCH_TILT_PER_OCTAVE) == pytest.approx(want, rel=1e-12)
            assert pitch_tilt(n, float(f0)) == pytest.approx(want, rel=1e-12)


def test_params_drive_spectrum():
    steeper = SpectrumParams(slope=3.0, tilt=0.4)
    s = make_spectrum("mixture", steeper)
    assert s(4, 261.63) == pytest.approx(4 ** -3.0)
    assert SpectrumParams().tilt == PITCH_TILT_PER_OCTAVE


def test_harmonic_table_scales_harmonics():
    plain = make_spectrum("principal", SpectrumParams(slope=1.5))
    table = make_spectrum("principal", SpectrumParams(slope=1.5, harmonic_db=(0.0, -6.0206)))
    assert table(1, 261.63) == plain(1, 261.63)
    assert table(2, 261.63) == pytest.approx(0.5 * plain(2, 261.63), rel=1e-4)
    assert table(5, 261.63) == plain(5, 261.63)


def test_level_curve_interpolates_and_clamps():
    from sound.synth.voicing import level_curve_gain
    p = SpectrumParams(level_curve_db=(0.0, 0.0, 6.0206, 6.0206, -6.0206, -6.0206))
    assert level_curve_gain(SpectrumParams(), 60) == 1.0
    assert level_curve_gain(p, 60) == pytest.approx(2.0, rel=1e-4)
    assert level_curve_gain(p, 54) == pytest.approx(10 ** (3.0103 / 20), rel=1e-4)
    assert level_curve_gain(p, 20) == 1.0 and level_curve_gain(p, 120) == pytest.approx(0.5, rel=1e-4)


def test_cutoff_gain_curve():
    from sound.synth.voicing import SpectrumParams, cutoff_gain
    p = SpectrumParams(cutoff_curve_hz=(100.0, 1000.0, 1000.0, 1000.0, 1000.0, 1000.0))
    assert cutoff_gain(SpectrumParams(), 60, 5000.0) == 1.0
    assert cutoff_gain(p, 36, 100.0) == pytest.approx(2 ** -0.5)
    assert cutoff_gain(p, 36, 10.0) == pytest.approx(1.0, abs=1e-3)
    assert cutoff_gain(p, 36, 1000.0) < 0.02  # 2nd order: 40 dB per decade
    assert cutoff_gain(p, 24, 100.0) == cutoff_gain(p, 36, 100.0)  # flat below the first knot
    # log-linear: half way between 100 and 1000 Hz is ~316 Hz at note 42
    assert cutoff_gain(p, 42, 316.2) == pytest.approx(2 ** -0.5, rel=1e-2)
