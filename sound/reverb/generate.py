"""Built-in room impulses: noise shaped by a decay time per frequency band."""
from __future__ import annotations

import math

import numpy as np

from sound.reverb.spec import BAND_EDGES_HZ, MAX_LENGTH_S, ReverbSpec

# amplitude falls 60 dB over one RT60: exp(-LN1000 * t / rt60)
_LN1000 = math.log(1000.0)
_ONSET_S = 0.004
_FADE_OUT_S = 0.05
# Early reflections off the side walls, per channel (left, right): delay after
# the pre-delay and amplitude relative to the tail's peak. Tuned by ear.
_REFLECTION_MS = ((11, 23, 37, 53, 71), (17, 29, 43, 61, 79))
_REFLECTION_AMPS = (0.5, 0.4, 0.3, 0.22, 0.15)
_REFLECTION_LENGTH_S = 0.002
_REFLECTION_BAND_HZ = (500.0, 4000.0)


def _band_masks(n: int, sample_rate: int) -> list[np.ndarray]:
    """Smooth (raised-cosine, ~1/3 octave) rfft masks that add up to 1."""
    freqs = np.fft.rfftfreq(n, 1.0 / sample_rate)
    octaves = np.log2(np.maximum(freqs, 1e-3))
    cumulative = [np.ones_like(freqs)]
    for edge in BAND_EDGES_HZ:
        x = np.clip((octaves - math.log2(edge)) * 3.0 + 0.5, 0.0, 1.0)
        cumulative.append(0.5 - 0.5 * np.cos(np.pi * x))
    masks = [cumulative[i] - cumulative[i + 1] for i in range(len(BAND_EDGES_HZ))]
    masks.append(cumulative[-1])
    return masks


def band_noise(n: int, sample_rate: int, rng: np.random.Generator) -> list[np.ndarray]:
    """White noise split into the decay bands (they add back to the noise)."""
    white = rng.standard_normal(n)
    spectrum = np.fft.rfft(white)
    return [np.fft.irfft(spectrum * m, n) for m in _band_masks(n, sample_rate)]


def _burst(sample_rate: int, rng: np.random.Generator) -> np.ndarray:
    """A short mid-band noise burst with peak 1."""
    length = max(int(_REFLECTION_LENGTH_S * sample_rate), 8)
    size = 8 * length  # zero padded: the band filter must not wrap round
    spectrum = np.fft.rfft(rng.standard_normal(length), size)
    freqs = np.fft.rfftfreq(size, 1.0 / sample_rate)
    low, high = _REFLECTION_BAND_HZ
    spectrum[(freqs < low) | (freqs > high)] = 0.0
    burst = np.fft.irfft(spectrum, size)[:length] * np.hanning(length)
    return burst / max(float(np.max(np.abs(burst))), 1e-12)


def _add_reflections(out: np.ndarray, sample_rate: int, side: int, seed: int) -> None:
    rng = np.random.default_rng([seed, side])  # apart from the tail's noise
    peak = float(np.max(np.abs(out)))
    for delay_ms, amplitude in zip(_REFLECTION_MS[side], _REFLECTION_AMPS):
        burst = _burst(sample_rate, rng)
        start = int(delay_ms * 0.001 * sample_rate)
        part = out[start:start + len(burst)]  # a view; short near the end
        part += amplitude * peak * burst[:len(part)]


def _channel(spec: ReverbSpec, sample_rate: int, n: int, side: int) -> np.ndarray:
    seed = spec.seed * 2 + side
    rng = np.random.default_rng(seed)
    t = np.arange(n) / sample_rate
    out = np.zeros(n)
    for noise, mult in zip(band_noise(n, sample_rate, rng), spec.band_mult):
        out += noise * np.exp(-_LN1000 * t / (spec.rt60_mid_s * mult))
    out *= 1.0 - np.exp(-t / _ONSET_S)
    fade = int(_FADE_OUT_S * sample_rate)
    if 0 < fade < n:
        out[-fade:] *= np.linspace(1.0, 0.0, fade)
    _add_reflections(out, sample_rate, side, seed)
    energy = float(np.sqrt(np.sum(out * out)))
    if energy > 0.0:
        out /= energy  # unit energy: wet and dry have the same power on noise
    return out


def generate_impulse(spec: ReverbSpec, sample_rate: int) -> tuple[np.ndarray, np.ndarray]:
    """Deterministic float32 (left, right); the channels use different noise."""
    length = min(spec.length_s, MAX_LENGTH_S)
    n = max(int(length * sample_rate), 1)
    pre = int(spec.pre_delay_ms * 0.001 * sample_rate)
    channels = []
    for side in (0, 1):
        body = _channel(spec, sample_rate, n, side)
        channels.append(np.concatenate([np.zeros(pre), body]).astype(np.float32))
    return channels[0], channels[1]
