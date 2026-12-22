import dataclasses

import numpy as np
import pytest

from sound.synth import voicing
from tests.sound.conftest import load_native_or_skip
from tools.voice_fit.perceptual import SILENT_PENALTY, PerceptualEvaluator, cutoff_roughness
from tools.voice_fit.render import render_note
from tools.voice_fit.samples import PERCEPTUAL_HOLDOUT, Sample
from voicelib.wav import write_wav24

RATE = 48000
PRISTINE = dataclasses.replace(
    voicing.VOICINGS["principal"], params=voicing.SpectrumParams(slope=1.5, low_weights=(1.25, 1.1)),
    tau_ms=(20, 14, 10, 8), overshoot=(0, 0.3, 0.6, 0.8), overshoot_ms=25, chiff_gain=0.12, chiff_ms=18)
NOTES = [n for base in range(36, 89, 4) for n in (base, base + 1)]


@pytest.fixture(autouse=True)
def _pristine(monkeypatch):
    monkeypatch.setitem(voicing.VOICINGS, "principal", PRISTINE)


def f0_of(midi):
    return 440.0 * 2.0 ** ((midi - 69) / 12.0)


def write_set(root, truth, notes=NOTES):
    folder = root / "principal"
    folder.mkdir(parents=True, exist_ok=True)
    for midi in notes:
        f0 = f0_of(midi)
        s = Sample("principal", midi, None, RATE, np.zeros(1), slice(0, 1), slice(0, 1), f0, f0, ())
        x = render_note(s, truth, 3.0, clean=False)
        n = len(x)
        write_wav24(folder / f"{midi:03d}-x.wav", np.stack([x, x], axis=1), RATE, loops=((n // 10, n - n // 10),))
    return root


def tweaked(**params):
    return dataclasses.replace(PRISTINE, params=dataclasses.replace(PRISTINE.params, **params))


@pytest.fixture(scope="module")
def root(tmp_path_factory):
    load_native_or_skip()
    return write_set(tmp_path_factory.mktemp("rec"), dataclasses.replace(
        tweaked(slope=1.2, tilt=0.2), jitter_db=1.0, drift_cents=1.0, drift_amp=0.03))


@pytest.fixture(scope="module")
def evaluator(root):
    return PerceptualEvaluator(root, "principal")


def test_known_voicing_scores_better_than_wrong(evaluator):
    truth = dataclasses.replace(tweaked(slope=1.2, tilt=0.2), jitter_db=1.0, drift_cents=1.0, drift_amp=0.03)
    wrong = tweaked(slope=3.0, tilt=0.2)
    assert evaluator.score(truth) < evaluator.score(wrong)


def test_knots_need_two_notes(tmp_path):
    load_native_or_skip()
    write_set(tmp_path, PRISTINE, notes=[60])
    with pytest.raises(ValueError):
        PerceptualEvaluator(tmp_path, "principal")


def test_silent_candidate_is_finite(evaluator):
    value = evaluator.score(dataclasses.replace(PRISTINE, level=0.0))
    assert np.isfinite(value) and value >= SILENT_PENALTY


def test_noise_excess_flags_extra_noise(evaluator):
    truth = dataclasses.replace(tweaked(slope=1.2, tilt=0.2), jitter_db=1.0, drift_cents=1.0, drift_amp=0.03)
    loud = dataclasses.replace(truth, noise_gain=truth.noise_gain * 20.0)
    assert evaluator.noise_excess_db(loud) > 3.0
    assert evaluator.noise_excess_db(truth) <= 1.0
    assert evaluator.objective(loud) > evaluator.objective(truth)


def test_held_split_uses_held_notes(evaluator):
    held = evaluator.knots("held")
    assert held
    for notes in held.values():
        assert all(any(s.midi in r for r in PERCEPTUAL_HOLDOUT) for s in notes)
        assert len(notes) >= 2


def test_held_notes_are_interleaved_with_training_notes(evaluator):
    """A whole held octave would leave the register knot inside it without a training note."""
    train = [s.midi for s in evaluator.train]
    assert evaluator.held
    for s in evaluator.held:
        assert min(abs(s.midi - m) for m in train) <= 3


def test_cutoff_roughness_ignores_steady_trends_and_counts_zigzags():
    assert cutoff_roughness(()) == 0.0
    assert cutoff_roughness((1000, 2000, 4000, 8000, 16000, 16000)) == pytest.approx(0.5)  # only the final bend
    assert cutoff_roughness((8000,) * 6) == 0.0
    # one dark register between open ones: second differences 3, -6, 3 octaves
    assert cutoff_roughness((8000, 8000, 1000, 8000, 8000, 8000)) == pytest.approx(2.5 + 5.5 + 2.5)


def test_objective_penalises_a_jagged_cutoff_curve(evaluator):
    jagged = tweaked(cutoff_curve_hz=(16000, 16000, 4000, 16000, 16000, 16000))
    extra = evaluator.objective(jagged) - evaluator.score(jagged, "train")
    noise = 0.5 * max(0.0, evaluator.noise_excess_db(jagged) - 1.0)
    assert extra - noise == pytest.approx(0.1 * cutoff_roughness(jagged.params.cutoff_curve_hz))
