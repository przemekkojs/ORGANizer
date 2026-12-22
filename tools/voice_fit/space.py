"""Per-type search space over the steady-state spectrum constants."""
from __future__ import annotations

import dataclasses

from sound.synth.voicing import LEVEL_KNOTS, TypeVoicing

TILT_RANGE = (0.0, 1.2)
UPPER_DB_RANGE = (-36.0, 0.0)
SCALE = (0.5, 2.0)  # bounds are the default times these
NO_CUTOFF_HZ = 16000.0
NOISE_GAIN_MIN = 0.001  # x the current noise gain: -60 dB, i.e. practically none


def _around(trial, name: str, default: float, log: bool = False) -> float:
    return trial.suggest_float(name, default * SCALE[0], default * SCALE[1], log=log)


def suggest(trial, voice_type: str, base: TypeVoicing) -> TypeVoicing:
    """The candidate for ``trial``: ``base`` with spectrum parameters drawn from the study."""
    p = base.params
    changes: dict[str, object] = {"tilt": trial.suggest_float("tilt", *TILT_RANGE)}
    if voice_type == "flute":
        changes["low_weights"] = tuple(
            _around(trial, f"low{n}", w, log=True) for n, w in zip((2, 3, 4), p.low_weights))
        changes["tail_slope"] = _around(trial, "tail_slope", p.tail_slope)
    else:
        changes["slope"] = _around(trial, "slope", p.slope)
    if voice_type in ("reed", "string"):
        changes["formant_hz"] = _around(trial, "formant_hz", p.formant_hz)
        changes["formant_width_hz"] = _around(trial, "formant_width_hz", p.formant_width_hz)
        changes["formant_gain"] = _around(trial, "formant_gain", p.formant_gain)
    return dataclasses.replace(base, params=dataclasses.replace(p, **changes))


def suggest_attack(trial, base: TypeVoicing) -> TypeVoicing:
    """``base`` (steady constants frozen) with attack constants drawn from the study."""
    tau = tuple(trial.suggest_float(f"tau{b}", t * 0.25, t * 4.0, log=True) for b, t in enumerate(base.tau_ms))
    over = tuple(trial.suggest_float(f"over{b}", 0.0, 1.2) for b in range(4))
    return dataclasses.replace(
        base, tau_ms=tau, overshoot=over,
        overshoot_ms=trial.suggest_float("over_ms", base.overshoot_ms * 0.25, base.overshoot_ms * 4.0, log=True),
        chiff_gain=trial.suggest_float("chiff_gain", 0.0, max(0.3, base.chiff_gain * 3.0)),
        chiff_ms=trial.suggest_float("chiff_ms", base.chiff_ms * 0.25, base.chiff_ms * 4.0, log=True))


def _knot_f0(midi: int) -> float:
    return 440.0 * 2.0 ** ((midi - 69) / 12.0)


def suggest_perceptual(trial, voice_type: str, base: TypeVoicing) -> TypeVoicing:
    """The spectrum space of `suggest` plus noise, drift, detune, jitter and a low-pass curve (>= 2 x f0 at every knot)."""
    spectral = suggest(trial, voice_type, base)
    cutoff = tuple(trial.suggest_float(f"cut{i}", 2.0 * _knot_f0(k), NO_CUTOFF_HZ, log=True)
                   for i, k in enumerate(LEVEL_KNOTS))
    if all(c >= NO_CUTOFF_HZ * 0.999 for c in cutoff):
        cutoff = ()
    params = dataclasses.replace(spectral.params, cutoff_curve_hz=tuple(round(c) for c in cutoff))
    if base.params.upper_db is not None:
        params = dataclasses.replace(params, upper_db=trial.suggest_float("upper_db", *UPPER_DB_RANGE))
    return dataclasses.replace(
        spectral, params=params,
        noise_gain=_around_scaled(trial, "noise_gain", base.noise_gain, NOISE_GAIN_MIN, 4.0, log=True),
        noise_q=_around_scaled(trial, "noise_q", base.noise_q, 0.5, 2.0),
        noise_harmonic=_around_scaled(trial, "noise_harmonic", base.noise_harmonic, 0.5, 2.0),
        drift_cents=trial.suggest_float("drift_cents", 0.0, 2.0),
        drift_amp=trial.suggest_float("drift_amp", 0.0, 0.06),
        detune_cents=trial.suggest_float("detune_cents", 0.0, 3.0),
        jitter_db=trial.suggest_float("jitter_db", 0.0, 2.0))


def _around_scaled(trial, name: str, default: float, low: float, high: float, log: bool = False) -> float:
    return trial.suggest_float(name, default * low, default * high, log=log)


def baseline_params(voice_type: str, base: TypeVoicing) -> dict[str, float]:
    """The study parameters that reproduce ``base`` (clamped into the search ranges): the first trial of a study."""
    p = base.params
    out: dict[str, float] = {"tilt": min(max(p.tilt, TILT_RANGE[0]), TILT_RANGE[1])}

    def around(name: str, value: float) -> None:
        out[name] = min(max(value, value * SCALE[0]), value * SCALE[1])

    if voice_type == "flute":
        for n, w in zip((2, 3, 4), p.low_weights):
            around(f"low{n}", w)
        around("tail_slope", p.tail_slope)
    else:
        around("slope", p.slope)
    if voice_type in ("reed", "string"):
        around("formant_hz", p.formant_hz)
        around("formant_width_hz", p.formant_width_hz)
        around("formant_gain", p.formant_gain)
    curve = p.cutoff_curve_hz or (NO_CUTOFF_HZ,) * len(LEVEL_KNOTS)
    for i, k in enumerate(LEVEL_KNOTS):
        out[f"cut{i}"] = min(max(curve[i], 2.0 * _knot_f0(k)), NO_CUTOFF_HZ)
    out["noise_gain"] = base.noise_gain
    out["noise_q"] = base.noise_q
    out["noise_harmonic"] = base.noise_harmonic
    out["drift_cents"] = min(base.drift_cents, 2.0)
    out["drift_amp"] = min(base.drift_amp, 0.06)
    out["detune_cents"] = min(base.detune_cents, 3.0)
    out["jitter_db"] = min(base.jitter_db, 2.0)
    if p.upper_db is not None:
        out["upper_db"] = min(max(p.upper_db, UPPER_DB_RANGE[0]), UPPER_DB_RANGE[1])
    return out
