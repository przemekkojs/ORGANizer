"""Builds the band tables and static vector of one synth pipe (numpy)."""
from __future__ import annotations

import math
from collections.abc import Mapping
from fractions import Fraction

import numpy as np

from sound.sources import Layer, SynthData
from sound.synth import layout as L
from sound.synth import mixture
from sound.synth.fit_data import Correction, correction_at, key_harmonic_db, upper_db
from sound.synth.variation import pipe_random
from sound.synth.voicing import (HEADROOM_CENTS, TARGET_RMS, cutoff_gain, level_curve_gain, pitch_tilt,
                                 voicing_for)
from sound.tuning import Tuning

_HEADROOM = 2.0 ** (HEADROOM_CENTS / 1200.0)
_TAPER_START = 0.38
_TAPER_END = 0.45


def harmonic_weight(n: int, f0: float, sample_rate: int) -> float:
    """1 below 0.38 sr, a raised-cosine taper up to 0.45 sr, then 0 (with pitch headroom)."""
    fn = n * f0 * _HEADROOM
    lo, hi = _TAPER_START * sample_rate, _TAPER_END * sample_rate
    if fn <= lo:
        return 1.0
    if fn >= hi:
        return 0.0
    return 0.5 * (1.0 + math.cos(math.pi * (fn - lo) / (hi - lo)))


def pitch_scale(f0: float, exponent: float) -> float:
    return min(3.0, max(0.4, (261.63 / f0) ** exponent))


QUINT_GAIN = 3.0      # extra amplitude of harmonic 3 at quint 1
NASAL_GAIN = 3.0      # extra amplitude at the formant centre at nasal 1
NASAL_HZ = 1200.0
NASAL_OCTAVES = 0.5   # formant width (one sigma)
UPPER_STREAM = 1000.0  # rank offset of the random stream of harmonics above 32


def _shape(voice_id: int, voice_type: str, note: int, f0: float, rank: float, rank_gain: float,
           sample_rate: int, quint: float, nasal: float, jitter: bool = True):
    """Harmonic amplitudes (not yet normalised) and phases, the factor that normalises
    them, and the pipe's random stream at the point the statics continue it."""
    v = voicing_for(voice_type)
    rank_gain *= level_curve_gain(v.params, note)
    rnd = pipe_random(voice_id, rank, note)
    jit_db = [rnd.uniform(-v.jitter_db, v.jitter_db) for _ in range(L.MAX_HARMONIC)]
    if not jitter:
        jit_db = [0.0] * L.MAX_HARMONIC
    phases = [rnd.uniform(0.0, 2.0 * math.pi) for _ in range(L.MAX_HARMONIC)]
    amps = [v.spectrum(n, f0) * pitch_tilt(n, f0, v.params.tilt) * cutoff_gain(v.params, note, n * f0) * 10.0 ** (jit_db[n - 1] / 20.0) * harmonic_weight(n, f0, sample_rate)
            for n in range(1, L.MAX_HARMONIC + 1)]
    if v.params.upper_db is not None:
        # Its own random stream, so harmonics 1..32 and the statics stay as they are without it.
        extra = pipe_random(voice_id, rank + UPPER_STREAM, note)
        level = 10.0 ** (v.params.upper_db / 20.0)
        for n in range(L.MAX_HARMONIC + 1, L.UPPER_HARMONIC + 1):
            drawn = extra.uniform(-v.jitter_db, v.jitter_db)
            gain = 10.0 ** ((drawn if jitter else 0.0) / 20.0)
            phases.append(extra.uniform(0.0, 2.0 * math.pi))
            amps.append(v.spectrum(n, f0) * pitch_tilt(n, f0, v.params.tilt) * cutoff_gain(v.params, note, n * f0)
                        * level * gain * harmonic_weight(n, f0, sample_rate))
    amps[2] *= 1.0 + QUINT_GAIN * quint
    if nasal:
        amps = [a * (1.0 + NASAL_GAIN * nasal * math.exp(-0.5 * (math.log2((i + 1) * f0 / NASAL_HZ) / NASAL_OCTAVES) ** 2))
                for i, a in enumerate(amps)]
    power = 0.5 * sum(a * a for a in amps)
    target = TARGET_RMS * v.level * rank_gain
    scale = target / math.sqrt(power) if power > 0 else 0.0
    return amps, phases, scale, rank_gain, rnd


def harmonic_amplitudes(voice_id: int, voice_type: str, note: int, frequency: float, rank: float,
                        rank_gain: float, sample_rate: int, quint: float = 0.0, nasal: float = 0.0,
                        jitter: bool = True) -> np.ndarray:
    """Uncorrected amplitudes of harmonics 1.. of one pipe, in table units."""
    amps, _phases, scale, _gain, _rnd = _shape(voice_id, voice_type, note, frequency, rank,
                                               rank_gain, sample_rate, quint, nasal, jitter)
    return np.array(amps) * scale


def _corrected(amps: list[float], correction: Correction, note: int, rank: float) -> list[float]:
    """``amps`` with the fit applied: a single-rank pipe by its own harmonics, a mixture
    rank by the harmonics of the key. Applied after normalising, so level changes stay."""
    row = correction_at(correction, note)
    if rank:
        db = [key_harmonic_db(row, rank * n) for n in range(1, len(amps) + 1)]
    else:
        above = upper_db(row)
        db = [row[i] if i < len(row) else above for i in range(len(amps))]
    return [a * 10.0 ** (d / 20.0) for a, d in zip(amps, db)]


def build_pipe_data(voice_id: int, voice_type: str, note: int, frequency: float, rank: int,
                    rank_gain: float, sample_rate: int, quint: float = 0.0,
                    nasal: float = 0.0, correction: Correction | None = None) -> SynthData | None:
    f0 = frequency
    if harmonic_weight(1, f0, sample_rate) <= 0.0:
        return None
    v = voicing_for(voice_type)
    amps, phases, scale, rank_gain, rnd = _shape(voice_id, voice_type, note, f0, rank, rank_gain,
                                                 sample_rate, quint, nasal)
    if correction:
        amps = _corrected(amps, correction, note, rank)
    spec = np.zeros((len(L.BANDS), L.TABLE_LEN // 2 + 1), dtype=np.complex128)
    for b, band in enumerate(L.BANDS):
        if b == len(L.BANDS) - 1:
            band = range(band[0], len(amps) + 1)
        for n in band:
            spec[b, n] = -0.5j * L.TABLE_LEN * amps[n - 1] * scale * complex(
                math.cos(phases[n - 1]), math.sin(phases[n - 1]))
    tables = np.ascontiguousarray(np.fft.irfft(spec, L.TABLE_LEN, axis=1), dtype=np.float32)

    def jitter(x: float) -> float:
        return 1.0 + x * rnd.uniform(-1.0, 1.0)

    sr = float(sample_rate)
    s = np.zeros(L.STATIC_LEN, dtype=np.float64)
    ps5, ps3 = pitch_scale(f0, 0.5), pitch_scale(f0, 0.3)
    for b in range(4):
        s[L.S_TAU0 + b] = v.tau_ms[b] / 1000.0 * ps5 * jitter(0.12)
    for b in range(4):
        s[L.S_OVER0 + b] = v.overshoot[b] * jitter(0.15)
    s[L.S_OVER_TAU] = v.overshoot_ms / 1000.0 * ps5
    s[L.S_REL_TAU] = v.release_ms / 1000.0 * ps3
    s[L.S_CHIFF_GAIN] = v.chiff_gain * TARGET_RMS * v.level * rank_gain * jitter(0.20)
    s[L.S_CHIFF_FREQ] = min(0.4 * sr, f0 * v.chiff_harmonic * jitter(0.05))
    s[L.S_CHIFF_Q] = v.chiff_q
    s[L.S_CHIFF_TAU] = v.chiff_ms / 1000.0 * ps3
    s[L.S_NOISE_GAIN] = v.noise_gain * TARGET_RMS * v.level * rank_gain * jitter(0.15)
    s[L.S_NOISE_FREQ] = min(0.4 * sr, max(200.0, f0 * v.noise_harmonic))
    s[L.S_NOISE_Q] = v.noise_q
    # The core places each pipe (sound.spatial): S_PAN stays 0. The draw is kept
    # so the later random values do not move.
    rnd.uniform(0.0, 1.0)
    s[L.S_DETUNE] = v.detune_cents * rnd.uniform(-1.0, 1.0)
    s[L.S_DRIFT_RATE] = rnd.uniform(*v.drift_rate_hz)
    s[L.S_DRIFT_PITCH] = v.drift_cents
    s[L.S_DRIFT_AMP] = v.drift_amp
    s[L.S_OCTAVE_POS] = (note - 60) / 12.0
    return SynthData(tables, s.astype(np.float32), voice_id, sample_rate)


class SynthPipe:
    """What ``Voice.pipe(note)`` returns for a synth voice."""

    def __init__(self, voice_id: int, voice_type: str, footage: Fraction | None, note: int,
                 tuning: Tuning, sample_rate: int, choruses: int,
                 params: Mapping[str, float] | None = None,
                 correction: Correction | None = None) -> None:
        self.correction = correction
        self.voice_id = voice_id
        self.voice_type = voice_type
        self.note = note
        self.sample_rate = sample_rate
        params = params or {}
        self.quint, self.nasal = float(params.get("quint", 0.0)), float(params.get("nasal", 0.0))
        detune = 2.0 ** (float(params.get("detune_cents", 0.0)) / 1200.0)
        if voice_type == "mixture":
            harmonics = mixture.composition(note, footage, choruses)
            gains = mixture.rank_gains(harmonics)
            key = tuning.key_frequency(note)
            self.ranks = tuple((h, key * h, g) for h, g in zip(harmonics, gains))
        else:
            self.ranks = ((0, tuning.pipe_frequency(note, footage), 1.0),)
        self.ranks = tuple((h, f * detune, g) for h, f, g in self.ranks)
        self._audible = tuple(r for r in self.ranks
                              if harmonic_weight(1, r[1], sample_rate) > 0.0)
        self.audible = bool(self._audible)

    @property
    def frequency(self) -> float:
        """Pitch of the lowest rank (for display and tests)."""
        return self.ranks[0][1]

    def layers(self) -> tuple[Layer, ...]:
        out = []
        for h, freq, gain in self._audible:
            def build(h=h, freq=freq, gain=gain):
                return build_pipe_data(self.voice_id, self.voice_type, self.note, freq, h,
                                       gain, self.sample_rate, self.quint, self.nasal,
                                       self.correction)
            out.append(Layer(("synth", self.voice_id, self.note, h), build,
                             freq / self.sample_rate, 1.0))
        return tuple(out)
