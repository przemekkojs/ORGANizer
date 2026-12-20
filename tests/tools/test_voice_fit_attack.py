import dataclasses

import numpy as np
import pytest

from sound.synth import voicing
from tests.sound.conftest import load_native_or_skip
from tests.tools.test_voice_fit_fit import PRISTINE
from tools.voice_fit.attack import align, attack_features
from tools.voice_fit.fit import fit_attack
from tools.voice_fit.render import render_window
from tools.voice_fit.samples import Sample
from voicelib.wav import write_wav24

RATE = 48000
NOTES = (48, 52, 56, 60, 64, 68, 72, 76)


def burst(n=24000, delay=0):
    t = np.arange(n) / RATE
    env = np.minimum(1.0, t / 0.05)
    x = env * np.sin(2 * np.pi * 261.63 * t)
    return np.concatenate([np.zeros(delay), x])


def test_align_recovers_offset():
    syn = burst()
    ref = burst(delay=840)[: len(syn)]
    assert abs(align(ref, syn, RATE) - 840) <= 8
    assert abs(align(syn, ref, RATE) + 840) <= 8


def test_attack_features_shape():
    f = attack_features(burst(), RATE, 261.63)
    assert f.shape == (4, 30)
    assert f[0, 0] < f[0, -1]  # the fundamental rises


@pytest.mark.slow
def test_fit_attack_recovers_tau(tmp_path, monkeypatch):
    load_native_or_skip()
    monkeypatch.setitem(voicing.VOICINGS, "principal", PRISTINE)
    base = PRISTINE
    truth = dataclasses.replace(base, tau_ms=tuple(2 * t for t in base.tau_ms))
    folder = tmp_path / "principal"
    folder.mkdir()
    for midi in NOTES:
        f0 = 440.0 * 2.0 ** ((midi - 69) / 12.0)
        s = Sample("principal", midi, None, RATE, np.zeros(1), slice(0, 1), slice(0, 1), f0, f0, ())
        x = render_window(s, truth, 2.0, 0.0)
        n = len(x)
        write_wav24(folder / f"{midi:03d}-x.wav", np.stack([x, x], axis=1), RATE, loops=((n // 3, n - n // 10),))
    fitted = fit_attack(tmp_path, "principal", base, trials=80, jobs=1, out=tmp_path / "o")
    # only the fundamental band is identifiable to 25 %; band 2 is weak, the upper bands sit below the noise
    assert 0.75 < fitted.tau_ms[0] / truth.tau_ms[0] < 1.25
    assert 0.5 < fitted.tau_ms[1] / truth.tau_ms[1] < 1.5
