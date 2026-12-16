import json
import math
import random
import subprocess
import sys

import pytest

from tests.voicelib.builders import write_wav
from tests.voicelib.test_imports import ROOT
from voicelib.organ.model import SampleRef
from voicelib.pitch import (PitchSample, SourceTuning, estimate_tuning, layer_recorded_pitch,
                            measure_pitch, nominal_hz, sounding_note, tuning_from_temperament)
from voicelib.temperament import BUILTIN_TEMPERAMENTS
from voicelib.wav import read_wav_info

WERCK = (11.7, 2.0, 3.9, 5.9, 2.0, 9.8, 0.0, 7.8, 3.9, 0.0, 7.8, 3.9)


def synth_samples(a4, offsets, jitter_seed=1):
    rnd = random.Random(jitter_seed)
    out = []
    for harmonic in (4, 8, 16):
        for note in range(36, 97):
            nominal = nominal_hz(note, harmonic)
            cents = (1200 * math.log2(a4 / 440) + offsets[note % 12] - offsets[9]
                     + rnd.gauss(0, 1))
            out.append(PitchSample(sounding_note(note, harmonic), harmonic,
                                   nominal * 2 ** (cents / 1200), nominal, "Principal"))
    return out


def ref(method, harmonic=None, note=None, value=None):
    return SampleRef(1, 1, "a.wav", method, harmonic, note, value)


def wav(tmp_path, **kwargs):
    return read_wav_info(write_wav(tmp_path / "a.wav", [0.0] * 8, **kwargs))


def test_nominal_hz_and_sounding_note():
    assert nominal_hz(69, 8) == pytest.approx(440.0)
    assert nominal_hz(36, 16) == pytest.approx(130.8128, abs=1e-4)
    assert (sounding_note(60, 8), sounding_note(60, 16), sounding_note(60, 24)) == (60, 72, 79)


@pytest.mark.parametrize("harmonic", [None, 0, -8, math.nan, math.inf])
def test_nominal_hz_without_a_usable_harmonic(harmonic):
    assert nominal_hz(60, harmonic) is None
    assert sounding_note(60, harmonic) is None


def test_estimate_recovers_a_and_temperament():
    t = estimate_tuning(synth_samples(415.0, WERCK), "measured")
    assert t.a4_hz == pytest.approx(415.0, abs=0.3)
    assert all(abs(a - b) <= 1.5 for a, b in zip(t.offsets_cents, WERCK))
    assert (t.source, t.temperament_name, t.samples_used) == ("measured", None, 183)


def test_celeste_mutation_and_outliers_are_ignored():
    s = synth_samples(440.0, (0,) * 12)
    s += [PitchSample(60, 8, 300.0, 261.63, "Voix celeste 8"),
          PitchSample(67, 24, 400.0, 392.0, "Nasard"),
          PitchSample(62, 8, 330.0, 293.66, "Principal")]  # +200 cents outlier
    t = estimate_tuning(s, "measured")
    assert t.a4_hz == pytest.approx(440.0, abs=0.3) and max(map(abs, t.offsets_cents)) < 1.5
    assert t.samples_used == 183


@pytest.mark.parametrize("name", ["Voix c�leste 8", "Unda Maris 8", "Vox coelestis",
                                  "Schwebung 8", "Vox Angelica", "Mixtur IV"])
def test_excluded_rank_names(name):
    assert estimate_tuning([PitchSample(69, 8, 440.0, 440.0, name)], "measured").samples_used == 0


def test_sparse_pitch_classes_take_the_global_median():
    s = [PitchSample(60 + pc, 8, hz * 2 ** (10 / 1200), hz, "Principal")
         for pc, hz in ((0, 261.63), (9, 440.0))]
    t = estimate_tuning(s, "definition")
    assert t.a4_hz == pytest.approx(440 * 2 ** (10 / 1200), abs=0.01)
    assert t.offsets_cents == (0.0,) * 12


def test_no_samples_is_unknown_not_equal():
    assert estimate_tuning([], "measured") == SourceTuning(440.0, (0.0,) * 12, "unknown", None, 0)
    bad = [PitchSample(69, 8, hz, 440.0, "Principal") for hz in (0.0, -1.0, math.nan, math.inf)]
    bad.append(PitchSample(69, 8, 440.0, 0.0, "Principal"))
    assert estimate_tuning(bad, "measured").source == "unknown"


def test_tuning_from_temperament_and_json():
    t = tuning_from_temperament(BUILTIN_TEMPERAMENTS["vallotti"])
    assert (t.a4_hz, t.source, t.temperament_name, t.samples_used) == (440.0, "file",
                                                                       "Vallotti", 0)
    assert t.offsets_cents == BUILTIN_TEMPERAMENTS["vallotti"].offsets_cents
    assert SourceTuning.from_json(json.loads(json.dumps(t.to_json()))) == t


def test_recorded_pitch_sources(tmp_path):
    assert layer_recorded_pitch(ref(4, value=261.5), None) == (261.5, "definition")
    hz, source = layer_recorded_pitch(ref(3, harmonic=8, note=36), None)
    assert (hz, source) == (pytest.approx(65.406, abs=1e-3), "equal-a440")
    info = wav(tmp_path, unity_note=57, pitch_fraction=2 ** 31)
    for method in (1, 2):
        hz, source = layer_recorded_pitch(ref(method), info)
        assert (hz, source) == (pytest.approx(440 * 2 ** ((57.5 - 69) / 12)), "smpl")


def test_recorded_pitch_unknown(tmp_path):
    unknown = (None, "unknown")
    assert layer_recorded_pitch(ref(1), wav(tmp_path)) == unknown  # no smpl
    assert layer_recorded_pitch(ref(1), wav(tmp_path, unity_note=0)) == unknown
    assert layer_recorded_pitch(ref(1), None) == unknown
    for value in (None, 0.0, -5.0, math.nan, math.inf):
        assert layer_recorded_pitch(ref(4, value=value), None) == unknown
    assert layer_recorded_pitch(ref(3, note=36), None) == unknown
    assert layer_recorded_pitch(ref(3, harmonic=-8, note=36), None) == unknown
    assert layer_recorded_pitch(ref(3, harmonic=8, note=10 ** 9), None) == unknown
    assert layer_recorded_pitch(ref(5, value=12.0), None) == unknown


def test_noise_dummy():
    assert layer_recorded_pitch(ref(4, value=100.0), None) == (None, "unknown")
    assert layer_recorded_pitch(ref(4, value=100.0), None,
                                pipe_harmonic=8) == (100.0, "definition")


def tone(sr, n, hz):
    return [0.4 * math.sin(2 * math.pi * hz * i / sr)
            + 0.2 * math.sin(4 * math.pi * hz * i / sr) for i in range(n)]


@pytest.mark.parametrize("hz", [65.41, 220.0, 261.63, 1046.5])
def test_measure_pitch_on_synthetic_loop(tmp_path, hz):
    sr = n = 48000
    period = sr / hz
    cycles = int(n * 0.8 / period)
    loop_len = round(cycles * period)
    p = write_wav(tmp_path / "s.wav", tone(sr, n, hz), loops=[(1000, 1000 + loop_len - 1)])
    got = measure_pitch(p, read_wav_info(p), hz * 1.01)
    assert abs(1200 * math.log2(got / (cycles * sr / loop_len))) < 1.0


def test_measure_pitch_without_loop(tmp_path):
    p = write_wav(tmp_path / "s.wav", [(v, v) for v in tone(48000, 30000, 220.0)], channels=2)
    got = measure_pitch(p, read_wav_info(p), 221.0)
    assert abs(1200 * math.log2(got / 220.0)) < 2.0


def test_measure_pitch_rejects_far_result(tmp_path):
    p = write_wav(tmp_path / "s.wav", tone(48000, 24000, 220.0), loops=[(1000, 20000)])
    assert measure_pitch(p, read_wav_info(p), 330.0) is None


def test_measure_pitch_bad_input_is_none(tmp_path):
    p = write_wav(tmp_path / "s.wav", tone(48000, 24000, 220.0))
    info = read_wav_info(p)
    for expected in (0.0, -1.0, math.nan, math.inf, 1e-300, 1e9):
        assert measure_pitch(p, info, expected) is None
    assert measure_pitch(tmp_path / "missing.wav", info, 220.0) is None
    silent = write_wav(tmp_path / "z.wav", [0.0] * 4000)
    assert measure_pitch(silent, read_wav_info(silent), 220.0) is None
    nan = write_wav(tmp_path / "n.wav", [math.nan] * 4000, float32=True)
    assert measure_pitch(nan, read_wav_info(nan), 220.0) is None
    short = write_wav(tmp_path / "t.wav", [0.1, -0.1])
    assert measure_pitch(short, read_wav_info(short), 220.0) is None


def test_numpy_only_imported_lazily():
    code = "import voicelib.pitch, sys; print('numpy' in sys.modules)"
    result = subprocess.run([sys.executable, "-c", code], cwd=ROOT,
                            capture_output=True, text=True, check=True)
    assert result.stdout.strip() == "False"


@pytest.mark.parametrize("loops", [
    [(1000, 20000), (100000, 300000)],  # the longest lies outside the data
    [(1000, 300000)],                   # ends outside it
])
def test_measure_pitch_clamps_loops_to_data(tmp_path, loops):
    p = write_wav(tmp_path / "s.wav", tone(48000, 24000, 220.0), loops=loops)
    got = measure_pitch(p, read_wav_info(p), 221.0)
    assert abs(1200 * math.log2(got / 220.0)) < 2.0
