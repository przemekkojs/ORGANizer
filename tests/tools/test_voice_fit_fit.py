import dataclasses

import numpy as np
import optuna
import pytest

from sound.synth import voicing
from tests.sound.conftest import load_native_or_skip
from tools.voice_fit.fit import EarlyStop, Evaluator, fit_type
from tools.voice_fit.render import render_note
from tools.voice_fit.samples import Sample
from voicelib.wav import write_wav24

RATE = 48000
PRISTINE = dataclasses.replace(  # the principal as it was before it was fitted: tests must not depend on shipped constants
    voicing.VOICINGS["principal"], params=voicing.SpectrumParams(slope=1.5, low_weights=(1.25, 1.1)),
    tau_ms=(20, 14, 10, 8), overshoot=(0, 0.3, 0.6, 0.8), overshoot_ms=25, chiff_gain=0.12, chiff_ms=18)
NOTES = (36, 40, 44, 48, 52, 56, 60, 64, 68, 72, 76, 80, 84, 88)


@pytest.fixture(autouse=True)
def _pristine_principal(monkeypatch):
    monkeypatch.setitem(voicing.VOICINGS, "principal", PRISTINE)


def write_note(folder, midi, x):
    n = len(x)
    write_wav24(folder / f"{midi:03d}-x.wav", np.stack([x, x], axis=1), RATE, loops=((n // 10, n - n // 10),))


def f0_of(midi):
    return 440.0 * 2.0 ** ((midi - 69) / 12.0)


@pytest.fixture(scope="module")
def known_root(tmp_path_factory):
    """Principal notes rendered from a known voicing (slope 1.2, tilt 0.2)."""
    load_native_or_skip()
    root = tmp_path_factory.mktemp("known")
    folder = root / "principal"
    folder.mkdir()
    base = PRISTINE
    truth = dataclasses.replace(base, params=dataclasses.replace(base.params, slope=1.2, tilt=0.2))
    for midi in NOTES:
        f0 = f0_of(midi)
        s = Sample("principal", midi, None, RATE, np.zeros(1), slice(0, 1), slice(0, 1), f0, f0, ())
        write_note(folder, midi, 0.5 * render_note(s, truth, 2.0) / 0.5 * 0.5)
    return root


@pytest.mark.slow
def test_recovers_known_voicing(known_root, tmp_path):
    result = fit_type(known_root, "principal", trials=60, jobs=2, out=tmp_path)
    assert np.mean(list(result.holdout_sc.values())) < 0.1
    assert abs(result.best.params.slope - 1.2) < 0.3
    assert not result.plateau


def test_early_stop():
    study = optuna.create_study(sampler=optuna.samplers.RandomSampler(seed=0))
    study.optimize(lambda t: t.suggest_float("x", 0, 1) * 0 + 1.0, n_trials=200, callbacks=[EarlyStop(30, 0.01)])
    assert len(study.trials) < 60


def test_plateau_flag(tmp_path):
    """Random harmonic levels per note: neither a smooth slope nor a shared table can express them."""
    load_native_or_skip()
    folder = tmp_path / "principal"
    folder.mkdir()
    rng = np.random.default_rng(5)
    for midi in NOTES:
        f0 = f0_of(midi)
        t = np.arange(RATE * 2) / RATE
        x = sum(0.05 * 10 ** (rng.uniform(-15, 15) / 20) * np.sin(2 * np.pi * f0 * k * t)
                for k in range(1, 17) if f0 * k < 20000)
        write_note(folder, midi, x)
    result = fit_type(tmp_path, "principal", trials=12, jobs=1, out=tmp_path / "out")
    assert result.plateau is True
    assert result.holdout_sc and result.train_sc


def test_table_captures_shared_irregularity(tmp_path):
    """Even harmonics 15 dB down on every note: a smooth model cannot, a harmonic table can."""
    load_native_or_skip()
    base = PRISTINE
    table = tuple(-15.0 if n % 2 == 0 else 0.0 for n in range(1, 33))
    truth = dataclasses.replace(base, params=dataclasses.replace(base.params, harmonic_db=table))
    folder = tmp_path / "principal"
    folder.mkdir()
    for midi in NOTES:
        f0 = f0_of(midi)
        s = Sample("principal", midi, None, RATE, np.zeros(1), slice(0, 1), slice(0, 1), f0, f0, ())
        write_note(folder, midi, render_note(s, truth, 2.0))
    smooth = fit_type(tmp_path, "principal", trials=10, jobs=1, out=tmp_path / "a", table=False)
    full = fit_type(tmp_path, "principal", trials=10, jobs=1, out=tmp_path / "b")
    mean = lambda r: np.mean(list(r.holdout_sc.values()))  # noqa: E731
    assert mean(smooth) > 0.15  # 0.18: the balance rules quieten what lies above 2 kHz
    assert mean(full) < 0.1
    assert full.best.params.harmonic_db[1] < -8.0 and full.best.params.harmonic_db[2] > -4.0


def test_seed_reproducible(known_root, tmp_path):
    a = fit_type(known_root, "principal", trials=10, jobs=1, out=tmp_path / "a", seed=7)
    b = fit_type(known_root, "principal", trials=10, jobs=1, out=tmp_path / "b", seed=7)
    assert a.best.params == b.best.params
    assert a.train_sc == b.train_sc


def test_evaluator_splits_octaves(known_root):
    e = Evaluator(known_root, "principal")
    assert sorted(s.midi for s in e.held) == [36, 40, 44, 72, 76, 80]
    assert 60 in {s.midi for s in e.train}


def test_second_run_is_a_fresh_study(known_root, tmp_path):
    a = fit_type(known_root, "principal", trials=6, jobs=1, out=tmp_path, seed=3, table=False)
    b = fit_type(known_root, "principal", trials=6, jobs=1, out=tmp_path, seed=3, table=False)
    assert a.trials == b.trials == 6
    assert b.fixed_gain_sc and set(b.fixed_gain_sc) >= set(b.train_sc)


def test_level_curve_recovered(tmp_path):
    load_native_or_skip()
    base = PRISTINE
    truth_db = (0.0, 0.0, 0.0, -6.0, -12.0, -12.0)
    truth = dataclasses.replace(base, params=dataclasses.replace(base.params, level_curve_db=truth_db))
    folder = tmp_path / "principal"
    folder.mkdir()
    for midi in NOTES:
        f0 = f0_of(midi)
        s = Sample("principal", midi, None, RATE, np.zeros(1), slice(0, 1), slice(0, 1), f0, f0, ())
        write_note(folder, midi, render_note(s, truth, 2.0))
    result = fit_type(tmp_path, "principal", trials=8, jobs=1, out=tmp_path / "o", table=False)
    mean = sum(truth_db) / 6
    got = result.best.params.level_curve_db
    for k in range(5):  # knot 96 has no recordings near it
        assert abs(got[k] - (truth_db[k] - mean)) < 3.0, (k, got)
