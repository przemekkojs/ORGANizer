import optuna
import pytest

from sound.synth.voicing import LEVEL_KNOTS, VOICINGS
from tools.voice_fit.space import NO_CUTOFF_HZ, baseline_params, suggest_perceptual


def draw(voice_type, seed, n=5):
    study = optuna.create_study(sampler=optuna.samplers.RandomSampler(seed=seed))
    out = []
    study.optimize(lambda t: out.append(suggest_perceptual(t, voice_type, VOICINGS[voice_type])) or 0.0, n_trials=n)
    return out


@pytest.mark.parametrize("voice_type", sorted(VOICINGS))
def test_cutoff_knots_stay_above_twice_f0(voice_type):
    for v in draw(voice_type, 1, 30):
        curve = v.params.cutoff_curve_hz
        if not curve:
            continue
        assert len(curve) == len(LEVEL_KNOTS)
        for knot, fc in zip(LEVEL_KNOTS, curve):
            assert fc >= 2.0 * 440.0 * 2.0 ** ((knot - 69) / 12.0) - 1.0
            assert fc <= NO_CUTOFF_HZ + 1.0


@pytest.mark.parametrize("voice_type", sorted(VOICINGS))
def test_new_fields_in_range(voice_type):
    base = VOICINGS[voice_type]
    for v in draw(voice_type, 2, 30):
        assert 0.001 * base.noise_gain * 0.999 <= v.noise_gain <= 4.0 * base.noise_gain * 1.001
        assert 0.5 * base.noise_q * 0.999 <= v.noise_q <= 2.0 * base.noise_q * 1.001
        assert 0.5 * base.noise_harmonic * 0.999 <= v.noise_harmonic <= 2.0 * base.noise_harmonic * 1.001
        assert 0.0 <= v.drift_cents <= 2.0 and 0.0 <= v.drift_amp <= 0.06
        assert 0.0 <= v.detune_cents <= 3.0 and 0.0 <= v.jitter_db <= 2.0


def test_string_and_mixture_share_the_space():
    for voice_type in ("string", "mixture"):
        assert all(len(v.params.cutoff_curve_hz) in (0, 6) for v in draw(voice_type, 3))


@pytest.mark.parametrize("voice_type", sorted(VOICINGS))
def test_baseline_reproduces_the_current_voicing(voice_type):
    base = VOICINGS[voice_type]
    got = suggest_perceptual(optuna.trial.FixedTrial(baseline_params(voice_type, base)), voice_type, base)
    for name in ("slope", "tilt", "formant_hz", "formant_width_hz", "formant_gain", "low_weights", "tail_slope"):
        assert getattr(got.params, name) == pytest.approx(getattr(base.params, name), rel=1e-9)
    for name in ("noise_gain", "noise_q", "noise_harmonic", "drift_cents", "drift_amp", "detune_cents", "jitter_db"):
        assert getattr(got, name) == pytest.approx(getattr(base, name), rel=1e-9)
    if not base.params.cutoff_curve_hz:
        assert got.params.cutoff_curve_hz == ()


@pytest.mark.parametrize("voice_type", sorted(VOICINGS))
def test_noise_can_be_switched_practically_off(voice_type):
    trial = optuna.create_study().ask()
    suggest_perceptual(trial, voice_type, VOICINGS[voice_type])
    assert trial.distributions["noise_gain"].low <= 0.001 * VOICINGS[voice_type].noise_gain * 1.001


def test_upper_db_is_searched_only_where_the_type_has_it():
    import optuna
    from sound.synth.voicing import VOICINGS
    from tools.voice_fit.space import baseline_params, suggest_perceptual

    for kind, expected in (("reed", True), ("principal", False)):
        base = VOICINGS[kind]
        start = baseline_params(kind, base)
        assert ("upper_db" in start) is expected
        got = suggest_perceptual(optuna.trial.FixedTrial(start), kind, base)
        assert got.params.upper_db == base.params.upper_db
