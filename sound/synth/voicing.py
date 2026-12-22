"""Per-type voicing constants and spectra (no numpy). Plan 7b edits this file."""
from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field

from sound.synth.layout import BANDS

TARGET_RMS = 0.9 / math.sqrt(2.0)
HARMONIC_JITTER_DB = 0.8
HEADROOM_CENTS = 25.0
REFERENCE_F0 = 261.63
# Higher pipes are softer: harmonic n gets n ** -(TILT * octaves above c4). 0 = off.
PITCH_TILT_PER_OCTAVE = 0.4


LEVEL_KNOTS = (36, 48, 60, 72, 84, 96)


def level_curve_gain(p: "SpectrumParams", note: int) -> float:
    """Linear gain of the level curve at MIDI ``note`` (1.0 without a curve)."""
    curve = p.level_curve_db
    if not curve:
        return 1.0
    if note <= LEVEL_KNOTS[0]:
        db = curve[0]
    elif note >= LEVEL_KNOTS[len(curve) - 1]:
        db = curve[-1]
    else:
        i = max(k for k in range(len(curve) - 1) if LEVEL_KNOTS[k] <= note)
        t = (note - LEVEL_KNOTS[i]) / (LEVEL_KNOTS[i + 1] - LEVEL_KNOTS[i])
        db = curve[i] * (1.0 - t) + curve[i + 1] * t
    return 10.0 ** (db / 20.0)


def cutoff_gain(p: "SpectrumParams", note: int, freq: float) -> float:
    """Amplitude of a 2nd-order low-pass (cutoff interpolated in log-Hz between `LEVEL_KNOTS`) at ``freq``; 1.0 without a curve."""
    curve = p.cutoff_curve_hz
    if not curve:
        return 1.0
    if note <= LEVEL_KNOTS[0]:
        fc = curve[0]
    elif note >= LEVEL_KNOTS[len(curve) - 1]:
        fc = curve[-1]
    else:
        i = max(k for k in range(len(curve) - 1) if LEVEL_KNOTS[k] <= note)
        t = (note - LEVEL_KNOTS[i]) / (LEVEL_KNOTS[i + 1] - LEVEL_KNOTS[i])
        fc = math.exp(math.log(curve[i]) * (1.0 - t) + math.log(curve[i + 1]) * t)
    return 1.0 / math.sqrt(1.0 + (freq / fc) ** 4)


def pitch_tilt(n: int, f0: float, tilt: float = PITCH_TILT_PER_OCTAVE) -> float:
    """Per-type tilt: harmonic n gets n ** -(tilt * octaves above c4)."""
    if n <= 1 or f0 <= REFERENCE_F0 or tilt <= 0.0:
        return 1.0
    return n ** (-tilt * math.log2(f0 / REFERENCE_F0))


@dataclass(frozen=True)
class SpectrumParams:
    """Steady-state spectrum shape of one stop type; unused fields are 0.

    slope: harmonic n gets n ** -slope. tilt: see `pitch_tilt`.
    low_weights: flute = absolute amplitudes of harmonics 2..4; principal = multipliers.
    tail_slope: flute decay beyond harmonic 4. fundamental: string level of harmonic 1.
    formant_*: string = flat boost between hz +- width; reed = gaussian added on top.
    harmonic_db: correction in dB for harmonics 1..len (shared by every pitch); () = none.
    level_curve_db: level of the key in dB at MIDI notes `LEVEL_KNOTS` (linear in between, flat outside); () = flat.
    cutoff_curve_hz: low-pass cutoff in Hz at MIDI notes `LEVEL_KNOTS` (log-linear in between, flat outside); () = none.
    """

    slope: float = 1.0
    tilt: float = PITCH_TILT_PER_OCTAVE
    formant_hz: float = 0.0
    formant_width_hz: float = 0.0
    formant_gain: float = 0.0
    low_weights: tuple[float, ...] = ()
    tail_slope: float = 0.0
    fundamental: float = 0.0
    harmonic_db: tuple[float, ...] = ()
    level_curve_db: tuple[float, ...] = ()
    cutoff_curve_hz: tuple[float, ...] = ()


def make_spectrum(voice_type: str, p: SpectrumParams) -> Callable[[int, float], float]:
    base = _make_base_spectrum(voice_type, p)
    if not p.harmonic_db:
        return base
    factors = tuple(10.0 ** (db / 20.0) for db in p.harmonic_db)

    def corrected(n: int, f0: float) -> float:
        return base(n, f0) * (factors[n - 1] if n <= len(factors) else 1.0)
    return corrected


def _make_base_spectrum(voice_type: str, p: SpectrumParams) -> Callable[[int, float], float]:
    if voice_type == "flute":
        def flute(n: int, f0: float) -> float:
            if n == 1:
                return 1.0
            if n <= 4:
                return p.low_weights[n - 2]
            return p.low_weights[2] * (n / 4) ** -p.tail_slope
        return flute
    if voice_type == "string":
        def string(n: int, f0: float) -> float:
            if n == 1:
                return p.fundamental
            a = n ** -p.slope
            if p.formant_hz - p.formant_width_hz <= n * f0 <= p.formant_hz + p.formant_width_hz:
                a *= p.formant_gain
            return a
        return string
    if voice_type == "reed":
        def reed(n: int, f0: float) -> float:
            x = (n * f0 - p.formant_hz) / p.formant_width_hz
            return n ** -p.slope * (1.0 + p.formant_gain * math.exp(-(x ** 2)))
        return reed

    def plain(n: int, f0: float) -> float:
        a = n ** -p.slope
        if 2 <= n <= 1 + len(p.low_weights):
            a *= p.low_weights[n - 2]
        return a
    return plain


@dataclass(frozen=True)
class TypeVoicing:
    kind: str
    level: float
    params: SpectrumParams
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
    jitter_db: float = HARMONIC_JITTER_DB
    spectrum: Callable[[int, float], float] = field(init=False, compare=False, repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "spectrum", make_spectrum(self.kind, self.params))


VOICINGS: dict[str, TypeVoicing] = {
    "principal": TypeVoicing(
        "principal", 1.0, SpectrumParams(slope=2.498, tilt=0.01087, low_weights=(1.25, 1.1), harmonic_db=(-0.4578, 4.241, 7.408, 4.504, 2.809, 4.866, 4.18, 4.635, 4.312, 3.813, 2.992, 0.9294, 0.4558, -1.101, 0.2741, -1.698, -0.2634, 0.8895, 1.053, -0.3751, -1.434, 1.437, 5.232, 1.923, 3.893, 4.052, 3.754, 3.101, 0, 0, 0, 0), level_curve_db=(2.3, 0.9, -1.4, 0, 0.2, -2), cutoff_curve_hz=(1802, 1.472e+04, 2944, 1.505e+04, 1.322e+04, 1.236e+04)),
        (77.6, 22.43, 23.49, 8.99), (0.1961, 0.08781, 0.8807, 0.2766), 23.28, 110,
        0.158, 3, 6, 44.95, 0.03084, 3.397, 1.249, 0.6, 0.7904, (0.3, 0.8), 0.06536, 0.05573, jitter_db=0.1783),
    "flute": TypeVoicing(
        "flute", 0.85, SpectrumParams(slope=1, tilt=0.23, low_weights=(0.05032, 0.05619, 0.01308), tail_slope=2.555, level_curve_db=(0.8, 0.8, 5.7, 6.8, -6.3, -7.9)),
        (73.69, 6.074, 12.28, 17.19), (0.2466, 0.4361, 0.843, 0.3681), 25.93, 90,
        0.1435, 2, 8, 81.08, 0.018, 2, 2, 0.6, 1.2, (0.25, 0.7), 0.5, 0.03),
    "string": TypeVoicing(
        "string", 0.55,
        SpectrumParams(slope=2.125, tilt=0.4004, formant_hz=1650, formant_width_hz=2218, formant_gain=3.224, fundamental=0.7, level_curve_db=(0.2, 0.2, -0.4, -0.2, -0, 0.1), cutoff_curve_hz=(60, 1106, 1.255e+04, 9844, 1.6e+04, 9844)),
        (50, 34, 20, 12), (0, 0, 0.4, 1.0), 40, 130,
        0.06, 6, 5, 20, 0.014, 8, 1, 0.7, 1.5, (0.3, 0.9), 0.6, 0.025),
    "reed": TypeVoicing(
        "reed", 1.1, SpectrumParams(slope=1.116, tilt=0.4215, formant_hz=2484, formant_width_hz=1931, formant_gain=4.489, harmonic_db=(-2.259, 2.27, 4.221, 4.995, 1.561, 4.189, 4.394, 2.452, -2.29, -4.262, -4.233, -2.806, -6.62, -6.971, -8.612, -7.638, -9.651, -9.917, -13.69, -13.48, -11.67, -11.33, -11.77, -11.12, -11.93, -11.13, -11.29, -8.03, -11.97, -12.5, -8.956, -13.08), level_curve_db=(2.6, 2.6, 3, 2.5, -4.4, -6.2)),
        (8, 6, 5, 5), (0.2, 0.2, 0.1, 0), 15, 70,
        0.04, 8, 2, 8, 0.006, 6, 1, 0.5, 0.8, (0.2, 0.5), 0.3, 0.015),
    "mixture": TypeVoicing(
        "mixture", 0.9, SpectrumParams(slope=2.214, tilt=0.05925, level_curve_db=(1.7, 1.7, 1.1, -1.3, -0.9, -2.3), cutoff_curve_hz=(1.206e+04, 1.394e+04, 6108, 8720, 1.556e+04, 1.462e+04)),
        (14, 10, 8, 6), (0, 0.3, 0.5, 0.6), 20, 90,
        0.10, 2, 6, 12, 0.03186, 2.384, 0.9115, 0.8, 0.8569, (0.3, 0.9), 0.006459, 0.04521, jitter_db=1.07),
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
