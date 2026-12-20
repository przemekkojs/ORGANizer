"""Per-type voicing constants and spectra (no numpy). Plan 7b edits this file."""
from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

from sound.synth.layout import BANDS

TARGET_RMS = 0.9 / math.sqrt(2.0)
HARMONIC_JITTER_DB = 0.8
HEADROOM_CENTS = 25.0
REFERENCE_F0 = 261.63
# Higher pipes are softer: harmonic n gets n ** -(TILT * octaves above c4). 0 = off.
PITCH_TILT_PER_OCTAVE = 0.4


def pitch_tilt(n: int, f0: float) -> float:
    if n <= 1 or f0 <= REFERENCE_F0 or PITCH_TILT_PER_OCTAVE <= 0.0:
        return 1.0
    return n ** (-PITCH_TILT_PER_OCTAVE * math.log2(f0 / REFERENCE_F0))


def _principal(n: int, f0: float) -> float:
    a = n ** -1.15
    if n == 2:
        a *= 1.25
    elif n == 3:
        a *= 1.1
    return a


def _flute(n: int, f0: float) -> float:
    if n == 1:
        return 1.0
    return {2: 0.10, 3: 0.16, 4: 0.04}.get(n) or 0.04 * (n / 4) ** -2


def _string(n: int, f0: float) -> float:
    if n == 1:
        return 0.7
    a = n ** -0.75
    if 2000.0 <= n * f0 <= 4000.0:
        a *= 1.4
    return a


def _reed(n: int, f0: float) -> float:
    return n ** -0.55 * (1.0 + 1.5 * math.exp(-(((n * f0 - 1500.0) / 900.0) ** 2)))


def _mixture(n: int, f0: float) -> float:
    return n ** -1.35


@dataclass(frozen=True)
class TypeVoicing:
    level: float
    spectrum: Callable[[int, float], float]
    tau_ms: tuple[float, float, float, float]
    overshoot: tuple[float, float, float, float]
    overshoot_ms: float
    release_ms: float
    chiff_gain: float
    chiff_harmonic: float
    chiff_q: float
    chiff_ms: float
    noise_gain: float
    noise_harmonic: float
    noise_q: float
    pan_spread: float
    detune_cents: float
    drift_rate_hz: tuple[float, float]
    drift_cents: float
    drift_amp: float


VOICINGS: dict[str, TypeVoicing] = {
    "principal": TypeVoicing(
        1.0, _principal, (20, 14, 10, 8), (0, 0.3, 0.6, 0.8), 25, 110,
        0.12, 3, 6, 18, 0.010, 4, 1.5, 0.6, 1.0, (0.3, 0.8), 0.4, 0.02),
    "flute": TypeVoicing(
        0.85, _flute, (30, 20, 14, 12), (0, 0.6, 0.3, 0.2), 30, 90,
        0.20, 2, 8, 25, 0.018, 2, 2, 0.6, 1.2, (0.25, 0.7), 0.5, 0.03),
    "string": TypeVoicing(
        0.55, _string, (50, 34, 20, 12), (0, 0, 0.4, 1.0), 40, 130,
        0.06, 6, 5, 20, 0.014, 8, 1, 0.7, 1.5, (0.3, 0.9), 0.6, 0.025),
    "reed": TypeVoicing(
        1.1, _reed, (8, 6, 5, 5), (0.2, 0.2, 0.1, 0), 15, 70,
        0.04, 8, 2, 8, 0.006, 6, 1, 0.5, 0.8, (0.2, 0.5), 0.3, 0.015),
    "mixture": TypeVoicing(
        0.9, _mixture, (14, 10, 8, 6), (0, 0.3, 0.5, 0.6), 20, 90,
        0.10, 2, 6, 12, 0.008, 3, 1.5, 0.8, 1.5, (0.3, 0.9), 0.5, 0.02),
}


def voicing_for(voice_type: str) -> TypeVoicing:
    return VOICINGS.get(voice_type, VOICINGS["principal"])


def spectrum(voice_type: str, n: int, f0: float) -> float:
    return voicing_for(voice_type).spectrum(n, f0)


def band_energy(voice_type: str) -> tuple[float, float, float, float]:
    """Per band ``sum a_n**2`` at c4 (no jitter, no taper)."""
    v = voicing_for(voice_type)
    e = tuple(sum(v.spectrum(n, REFERENCE_F0) ** 2 for n in band) for band in BANDS)
    return e  # type: ignore[return-value]
