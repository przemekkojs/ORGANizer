import dataclasses
import shutil
import subprocess

import numpy as np
import pytest

from sound.synth import voicing
from tests.sound.conftest import load_native_or_skip
from tools.dev import render_synth
from tools.voice_fit.__main__ import build_parser
from tools.voice_fit.fit import FitResult, PerceptualSummary
from tools.voice_fit.report import load_result, patched_source, render_ab, save_result, write_patch, write_report
from voicelib.wav import write_wav24

RATE = 48000


def result_for(voice_type, plateau=False, **params):
    base = voicing.VOICINGS[voice_type]
    best = dataclasses.replace(base, params=dataclasses.replace(base.params, **params))
    return FitResult({60: 0.2, 64: 0.1}, {40: 0.5, 76: 0.4}, best, 1.5, plateau, voice_type, 42)


def git_apply(tmp_path, patch, check=False):
    target = tmp_path / "sound" / "synth"
    target.mkdir(parents=True, exist_ok=True)
    shutil.copy(render_synth.VOICING_FILE, target / "voicing.py")
    cmd = ["git", "apply"] + (["--check"] if check else []) + [str(patch)]
    return subprocess.run(cmd, cwd=tmp_path, capture_output=True, text=True)


@pytest.mark.parametrize("voice_type", sorted(voicing.VOICINGS))
def test_patch_applies(tmp_path, voice_type):
    params = {"slope": 1.234} if voice_type != "flute" else {"tail_slope": 3.1}
    attack = dataclasses.replace(voicing.VOICINGS[voice_type], tau_ms=(21, 15, 11, 9), chiff_ms=19)
    patch = write_patch(result_for(voice_type, tilt=0.31, **params), tmp_path / "out", attack)
    done = git_apply(tmp_path, patch, check=True)
    assert done.returncode == 0, done.stderr
    assert git_apply(tmp_path, patch).returncode == 0
    text = (tmp_path / "sound" / "synth" / "voicing.py").read_text()
    assert "tilt=0.31" in text and "(21, 15, 11, 9)" in text
    namespace = {}
    exec(compile(text, "voicing.py", "exec"), namespace)  # still valid Python
    assert namespace["VOICINGS"][voice_type].params.tilt == pytest.approx(0.31)
    assert namespace["VOICINGS"][voice_type].tau_ms == (21, 15, 11, 9)


def test_patched_source_leaves_other_types_alone():
    src = render_synth.VOICING_FILE.read_text(encoding="utf-8")
    new = patched_source(src, "reed", result_for("reed", slope=0.9).best)
    assert new.count(f"slope={voicing.VOICINGS['mixture'].params.slope:.4g}") == 1 and "slope=0.9" in new


def test_report_lists_plateau(tmp_path):
    path = write_report(result_for("principal", plateau=True, slope=1.3), voicing.VOICINGS["principal"], tmp_path)
    text = path.read_text()
    assert "PLATEAU" in text and "| 40 | hold-out | 0.500 |" in text
    assert "slope" in text and "1.5" in text and "1.3" in text


def test_result_roundtrip(tmp_path):
    attack = dataclasses.replace(voicing.VOICINGS["principal"], tau_ms=(21, 15, 11, 9))
    r = result_for("principal", slope=1.3, tilt=0.2)
    back, back_attack = load_result(save_result(r, tmp_path / "r.json", attack))
    assert back.best.params == r.best.params and back.holdout_sc == r.holdout_sc
    assert back_attack.tau_ms == (21, 15, 11, 9)


def test_ab_folders_created(tmp_path):
    load_native_or_skip()
    folder = tmp_path / "samples" / "principal"
    folder.mkdir(parents=True)
    t = np.arange(RATE * 2) / RATE
    for midi in (48, 60):
        x = 0.3 * np.sin(2 * np.pi * 440 * 2 ** ((midi - 69) / 12) * t)
        write_wav24(folder / f"{midi:03d}-x.wav", np.stack([x, x], axis=1), RATE, loops=((20000, 80000),))
    out = render_ab(result_for("principal", slope=2.0), tmp_path / "samples", tmp_path / "ab")
    for label in ("A-current", "B-fitted"):
        assert sorted(p.name for p in (out / label).glob("*.wav")) == ["principal-048.wav", "principal-060.wav"]


def test_patch_can_set_level(tmp_path):
    r = result_for("flute", tilt=0.3)
    r.gain_db = 6.0206
    patch = write_patch(r, tmp_path / "out", apply_level=True)
    assert git_apply(tmp_path, patch).returncode == 0
    text = (tmp_path / "sound" / "synth" / "voicing.py").read_text()
    namespace = {}
    exec(compile(text, "voicing.py", "exec"), namespace)
    assert namespace["VOICINGS"]["flute"].level == pytest.approx(0.85 * 2.0, rel=1e-3)
    assert "level" not in write_patch(r, tmp_path / "o2").read_text().replace("level_curve", "")


NOISE_FIELDS = dict(noise_gain=0.0123, noise_harmonic=5, noise_q=2.5, detune_cents=1.7, drift_rate_hz=(0.2, 0.9),
                    drift_cents=0.8, drift_amp=0.031, jitter_db=1.4)


def noisy_best(voice_type="string"):
    return dataclasses.replace(voicing.VOICINGS[voice_type], **NOISE_FIELDS)


def evaluated(src, voice_type):
    namespace = {}
    exec(compile(src, "voicing.py", "exec"), namespace)
    return namespace["VOICINGS"][voice_type]


@pytest.mark.parametrize("voice_type", sorted(voicing.VOICINGS))
def test_noise_fields_round_trip(voice_type):
    src = render_synth.VOICING_FILE.read_text(encoding="utf-8")
    got = evaluated(patched_source(src, voice_type, noisy_best(voice_type), noise=True), voice_type)
    for name, value in NOISE_FIELDS.items():
        assert getattr(got, name) == pytest.approx(value, rel=1e-3), name


def test_jitter_keyword_added_then_replaced():
    src = render_synth.VOICING_FILE.read_text(encoding="utf-8")
    once = patched_source(src, "string", noisy_best(), noise=True)
    twice = patched_source(once, "string", dataclasses.replace(noisy_best(), jitter_db=0.3), noise=True)
    had = src.count("jitter_db=")  # other types may already carry it
    assert once.count("jitter_db=") == had + 1 and twice.count("jitter_db=") == had + 1
    assert evaluated(twice, "string").jitter_db == pytest.approx(0.3)


def test_default_call_unchanged_without_noise_flag():
    src = render_synth.VOICING_FILE.read_text(encoding="utf-8")
    best = result_for("string", slope=1.5).best
    assert patched_source(src, "string", best) == patched_source(src, "string", best, noise=False)
    assert patched_source(src, "string", best).count("jitter_db=") == src.count("jitter_db=")


def test_noise_patch_applies(tmp_path):
    result = FitResult({60: 0.2}, {40: 0.5}, noisy_best(), 0.0, False, "string", 1)
    patch = write_patch(result, tmp_path / "out", noise=True)
    assert git_apply(tmp_path, patch).returncode == 0
    text = (tmp_path / "sound" / "synth" / "voicing.py").read_text()
    assert evaluated(text, "string").drift_cents == pytest.approx(0.8)


def perceptual_result(wins=True):
    summary = PerceptualSummary(
        {"train": {"primary": 2.0, "secondary": 3.0, "noise_excess_db": 0.0}, "held": {"primary": 2.5, "secondary": 3.5, "noise_excess_db": 0.0}},
        {"train": {"primary": 1.0, "secondary": 2.0, "noise_excess_db": 0.5}, "held": {"primary": 1.5, "secondary": 2.5, "noise_excess_db": 0.5}},
        0.4, 2.2, 0.5, wins)
    r = result_for("string", slope=1.3)
    r.perceptual = summary
    return r


def test_report_has_perceptual_table(tmp_path):
    text = write_report(perceptual_result(), voicing.VOICINGS["string"], tmp_path).read_text()
    assert "primary" in text and "secondary" in text and "static" in text
    assert "Keeps the current voicing" not in text


def test_report_says_current_kept_when_not_winning(tmp_path):
    text = write_report(perceptual_result(wins=False), voicing.VOICINGS["string"], tmp_path).read_text()
    assert "Keeps the current voicing: it does not win on both hold-out metrics." in text


def test_patch_contains_noise_fields_for_perceptual(tmp_path):
    r = perceptual_result()
    r.best = dataclasses.replace(r.best, drift_cents=0.77, jitter_db=1.2)
    text = write_patch(r, tmp_path / "out").read_text()
    assert "0.77" in text and "jitter_db=1.2" in text


def test_patch_is_empty_when_current_is_kept(tmp_path):
    assert write_patch(perceptual_result(wins=False), tmp_path / "out").read_text() == ""


def test_parser_default_metric():
    assert build_parser().parse_args(["fit", "--type", "string"]).metric == "perceptual"
    assert build_parser().parse_args(["fit", "--type", "string", "--metric", "sc"]).metric == "sc"
    assert build_parser().parse_args(["mixture"]).metric == "perceptual"
