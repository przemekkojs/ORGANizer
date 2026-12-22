import dataclasses
import json

import numpy as np
import optuna
import pytest

from sound.synth import voicing
from tests.sound.conftest import load_native_or_skip
from tests.tools.test_voice_fit_perceptual import PRISTINE, RATE, tweaked, write_set
from tools.voice_fit import fit as fit_module
from tools.voice_fit.fit import FitResult, PerceptualSummary, fit_perceptual, wins
from tools.voice_fit.guards import static_check, static_copy
from tools.voice_fit.features import interharmonic_db
from tools.voice_fit.perceptual import PerceptualEvaluator
from tools.voice_fit.report import load_result, save_result
from tools.voice_fit.space import baseline_params


@pytest.fixture(autouse=True)
def _pristine(monkeypatch):
    monkeypatch.setitem(voicing.VOICINGS, "principal", PRISTINE)


SMALL = [n for base in (48, 60, 72, 84) for n in range(base, base + 5)]  # two held notes (every third) per register
TRUTH = dataclasses.replace(tweaked(slope=1.1, tilt=0.3), jitter_db=1.5, drift_cents=1.5, drift_amp=0.05,
                            noise_gain=PRISTINE.noise_gain * 3.0, detune_cents=2.0)


@pytest.fixture(scope="module")
def root(tmp_path_factory):
    load_native_or_skip()
    return write_set(tmp_path_factory.mktemp("rec"), TRUTH, notes=SMALL)


def test_static_copy_is_periodic_and_quiet_between_harmonics():
    t = np.arange(RATE * 2) / RATE
    x = sum(np.sin(2 * np.pi * 262.0 * k * t + k) / k for k in range(1, 12)) + 0.05 * np.random.default_rng(0).standard_normal(len(t))
    copy = static_copy(x, RATE, 262.0)
    assert interharmonic_db(copy, RATE, 262.0) < -50.0
    assert interharmonic_db(x, RATE, 262.0) > interharmonic_db(copy, RATE, 262.0) + 10.0


def test_static_check_prefers_real(root):
    real, dead = static_check(PerceptualEvaluator(root, "principal"))
    assert real < dead


def test_scores_has_both_metrics_and_noise(root):
    scores = PerceptualEvaluator(root, "principal").scores(PRISTINE, "train")
    assert set(scores) == {"primary", "secondary", "noise_excess_db"}
    assert all(np.isfinite(v) for v in scores.values())


def test_fit_perceptual_starts_from_current_and_summarises(root, tmp_path, monkeypatch):
    splits = []

    class Spy(fit_module.Evaluator):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            splits.append({s.midi for s in self.held})

    monkeypatch.setattr(fit_module, "Evaluator", Spy)
    result = fit_perceptual(root, "principal", trials=3, jobs=1, out=tmp_path, table=False)
    p = result.perceptual
    assert p is not None and set(p.current) == set(p.fitted) == {"train", "held"}
    assert p.real_vs_real < p.real_vs_static
    first = optuna.load_study(study_name="principal-perceptual", storage=f"sqlite:///{(tmp_path / 'principal-perceptual.db').as_posix()}").trials[0]
    assert first.params == pytest.approx(baseline_params("principal", PRISTINE))
    # the level curve and harmonic table must not be trained on the notes the fit is judged on
    assert splits and splits[0] == {s.midi for s in PerceptualEvaluator(root, "principal").held}


def test_wins_needs_both_metrics():
    cur = {"held": {"primary": 1.0, "secondary": 1.0}}
    assert wins(cur, {"held": {"primary": 0.9, "secondary": 0.9}}, "held")
    assert not wins(cur, {"held": {"primary": 0.9, "secondary": 1.1}}, "held")
    assert not wins(cur, {"held": {"primary": 1.0, "secondary": 0.5}}, "held")


def test_not_winning_keeps_current(tmp_path):
    load_native_or_skip()
    exact = write_set(tmp_path / "rec", PRISTINE, notes=SMALL)  # recordings of the current voicing itself: nothing can beat it
    result = fit_perceptual(exact, "principal", trials=2, jobs=1, out=tmp_path / "o", table=False)
    assert not result.perceptual.wins
    assert result.best == PRISTINE


def test_seed_reproducible(root, tmp_path):
    a = fit_perceptual(root, "principal", trials=4, jobs=1, out=tmp_path / "a", seed=7, table=False)
    b = fit_perceptual(root, "principal", trials=4, jobs=1, out=tmp_path / "b", seed=7, table=False)
    assert a.best.params == b.best.params and a.best.noise_gain == b.best.noise_gain


def test_result_json_round_trip_with_perceptual(tmp_path):
    summary = PerceptualSummary({"train": {"primary": 1.0, "secondary": 2.0}, "held": {"primary": 1.5, "secondary": 2.5}},
                                {"train": {"primary": 0.5, "secondary": 1.0}, "held": {"primary": 0.7, "secondary": 1.2}},
                                0.4, 1.1, 0.6, True)
    best = dataclasses.replace(PRISTINE, noise_gain=0.05, drift_rate_hz=(0.1, 0.4), jitter_db=1.3)
    result = FitResult({60: 0.2}, {40: 0.5}, best, 0.0, False, "principal", 3, perceptual=summary)
    path = save_result(result, tmp_path / "r.json")
    loaded, _ = load_result(path)
    assert loaded.perceptual == summary
    assert (loaded.best.noise_gain, loaded.best.drift_rate_hz, loaded.best.jitter_db) == (0.05, (0.1, 0.4), 1.3)


def test_old_result_file_loads(tmp_path):
    result = FitResult({60: 0.2}, {40: 0.5}, PRISTINE, 0.0, False, "principal", 3)
    path = save_result(result, tmp_path / "r.json")
    data = json.loads(path.read_text())
    data.pop("perceptual", None)
    path.write_text(json.dumps(data))
    assert load_result(path)[0].perceptual is None


@pytest.mark.slow
def test_four_jobs_share_one_study(root, tmp_path):
    result = fit_perceptual(root, "principal", trials=10, jobs=4, out=tmp_path, table=False)
    assert result.trials >= 10
    study = optuna.load_study(study_name="principal-perceptual",
                              storage=f"sqlite:///{(tmp_path / 'principal-perceptual.db').as_posix()}")
    assert study.trials[0].params == pytest.approx(baseline_params("principal", PRISTINE))
