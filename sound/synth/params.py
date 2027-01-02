"""User parameters of a synth voice and their mapping to the live block (no numpy)."""
from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from fractions import Fraction

from sound.synth import mixture
from sound.synth.layout import LIVE_LEN
from sound.synth.voicing import band_energy


@dataclass(frozen=True)
class ParamSpec:
    minimum: float
    maximum: float
    default: float
    label: str
    advanced: bool = False
    integer: bool = False


PARAM_SPECS: dict[str, ParamSpec] = {
    "aggression": ParamSpec(0.0, 1.0, 0.5, "Aggression"),
    "brightness": ParamSpec(0.0, 1.0, 0.5, "Brightness"),
    "width": ParamSpec(0.0, 1.0, 0.5, "Width"),
    "volume_db": ParamSpec(-24.0, 6.0, 0.0, "Volume"),
    "noise": ParamSpec(0.0, 1.0, 0.5, "Noise", advanced=True),
    "attack": ParamSpec(0.25, 4.0, 1.0, "Attack time", advanced=True),
    "release": ParamSpec(0.25, 4.0, 1.0, "Release time", advanced=True),
    "progression": ParamSpec(-1.0, 1.0, 0.0, "Bass-treble progression", advanced=True),
    "choruses": ParamSpec(0, 10, 0, "Mixture choruses (0 = auto)", advanced=True, integer=True),
    "detune_cents": ParamSpec(-30.0, 30.0, 0.0, "Detune", advanced=True),
    "quint": ParamSpec(0.0, 1.0, 0.0, "Quint", advanced=True),
    "nasal": ParamSpec(0.0, 1.0, 0.0, "Nasal", advanced=True),
}

# Built into the pipe tables: a change rebuilds the voice's pipes.
BUILT_PARAMS = ("detune_cents", "quint", "nasal")

BRIGHT_DB_PER_BAND = 5.0
SHARP_DB = 3.0
TREBLE_DB_PER_OCTAVE = 3.0


def clean_params(raw: object) -> dict[str, float]:
    """Known keys, finite numbers, clamped; defaults are dropped."""
    return {k: v for k, v in clean_overrides(raw).items() if v != PARAM_SPECS[k].default}


def clean_overrides(raw: object) -> dict[str, float]:
    """Like `clean_params`, but a value equal to the default is kept: it overrides a name preset."""
    if not isinstance(raw, Mapping):
        return {}
    out: dict[str, float] = {}
    for key, spec in PARAM_SPECS.items():
        value = raw.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        value = float(value)
        if not math.isfinite(value):
            continue
        value = min(spec.maximum, max(spec.minimum, value))
        if spec.integer:
            value = float(round(value))
            if value == 1.0:
                value = 2.0
        out[key] = value
    return out


def resolved(params: Mapping[str, float]) -> dict[str, float]:
    return {key: float(params.get(key, spec.default)) for key, spec in PARAM_SPECS.items()}


def live_block(voice_type: str, params: Mapping[str, float]) -> tuple[float, ...]:
    p = resolved(params)
    t = 2.0 * (p["brightness"] - 0.5)
    s = 2.0 * (p["aggression"] - 0.5)
    gains = []
    for b in range(4):
        db = b * t * BRIGHT_DB_PER_BAND
        if b == 3:
            db += s * SHARP_DB
        elif b == 2:
            db += 0.5 * s * SHARP_DB
        gains.append(10.0 ** (db / 20.0))
    energy = band_energy(voice_type)
    after = sum(e * g * g for e, g in zip(energy, gains))
    c = math.sqrt(sum(energy) / after) if after > 0 else 1.0
    block = [0.0] * LIVE_LEN
    block[0] = 10.0 ** (p["volume_db"] / 20.0)
    for b in range(4):
        block[1 + b] = gains[b] * c
    block[5] = p["progression"] * TREBLE_DB_PER_OCTAVE
    block[6] = 2.0 ** (-s) * p["attack"]
    block[7] = 1.0 + 0.8 * s
    block[8] = (1.0 + s) ** 2
    block[9] = (2.0 * p["noise"]) ** 2
    block[10] = p["release"]
    block[11] = 2.0 * p["width"]
    return tuple(block)


def choruses_for(footage: Fraction | None, params: Mapping[str, float]) -> int:
    n = int(params.get("choruses", 0) or 0)
    return n if n else mixture.default_choruses(footage)
