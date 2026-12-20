"""Per-type search space over the steady-state spectrum constants."""
from __future__ import annotations

import dataclasses

from sound.synth.voicing import TypeVoicing

TILT_RANGE = (0.0, 1.2)
SCALE = (0.5, 2.0)  # bounds are the default times these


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
