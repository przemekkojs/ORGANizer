import subprocess
import sys
from dataclasses import replace
from pathlib import Path

from voicelib.compass.targets import (MAX_PIPE_HZ, missing_top_keys, plan_extension,
                                      target_top)
from voicelib.pitch import SourceTuning
from voicelib.voicefile import (AttackData, KeyLayers, LayerData, ReleaseData, SourceInfo,
                                VoiceFile)

ROOT = Path(__file__).resolve().parents[2]


def layer(note=60, hz=None, generated=False, rank="r"):
    freq = 440.0 * 2 ** ((note - 69) / 12) if note is not None else None
    return LayerData(
        rank=rank, pipe_id=1, harmonic=None, sounding_note=note, nominal_hz=freq,
        pitch_hz=hz if hz is not None else freq, pitch_source="measured",
        tuning_deviation_cents=0.0, gain_db=0.0,
        attack=AttackData("audio/a.wav", 0, 100, None, None),
        release=ReleaseData("audio/a.wav", 0, 50, None, False, False),
        sample_rate=48000, channels=2, bits=24, float_samples=False, generated=generated)


def voice(keys, compass=(36, 96), layers=None):
    source = SourceInfo("o", "o", "", "", "", "", "d", 1, "s", "", None, None)
    entries = tuple(KeyLayers(k, layers(k) if layers else (layer(k),)) for k in keys)
    tuning = SourceTuning(440.0, (0.0,) * 12, "unknown", None, 0)
    return VoiceFile("v", "V", "8'", "flute", False, source, compass, entries,
                     tuning, False, ())


def test_target_top_manual_and_pedal():
    assert target_top((36, 96)) == 96
    assert target_top((36, 65)) == 65
    assert target_top((36, 62)) == 65
    assert target_top((60, 91)) == 96
    assert target_top((53, 84)) == 96


def test_missing_keys_only_above_the_top():
    keys = [k for k in range(36, 90) if k != 50]
    assert missing_top_keys(keys, (36, 96)) == tuple(range(90, 97))
    assert missing_top_keys(range(36, 97), (36, 96)) == ()


def test_source_is_one_octave_down_then_two():
    plan = plan_extension(voice(range(36, 78)))
    by = {k.target: k for k in plan.keys}
    assert by[78].source == 66 and by[89].source == 77 and by[89].octaves == 1
    assert by[90].source == 66 and by[90].octaves == 2
    assert by[96].source == 72
    assert plan.skipped == ()


def test_targets_beyond_two_octaves_are_skipped():
    plan = plan_extension(voice(range(36, 60)))
    assert plan.skipped == tuple(range(84, 97))
    assert {k.target for k in plan.keys} == set(range(60, 84))


def test_unpitched_layers_are_reused():
    plan = plan_extension(voice(range(36, 90), layers=lambda k: (layer(k), layer(None))))
    key = plan.keys[0]
    assert [(p.mode, p.octaves) for p in key.layers] == [("transpose", key.octaves),
                                                           ("reuse", 0)]


def test_layers_above_the_pipe_limit_break_back():
    plan = plan_extension(voice(range(36, 90), layers=lambda k: (layer(k, hz=5000.0),)))
    p = plan.keys[0].layers[0]
    assert (p.mode, p.octaves) == ("break", 0)
    assert 5000.0 * 2 > MAX_PIPE_HZ


def test_generated_keys_are_not_sources():
    v = voice(range(36, 90))
    extra = tuple(KeyLayers(k, (layer(k, generated=True),)) for k in range(90, 97))
    v = replace(v, keys=v.keys + extra)
    assert plan_extension(v).keys == ()
    assert plan_extension(v).skipped == ()


def test_modules_are_numpy_free():
    code = ("import voicelib.compass, voicelib.compass.targets, sys; "
            "print('numpy' in sys.modules)")
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True,
                       text=True, check=True)
    assert r.stdout.strip() == "False"
