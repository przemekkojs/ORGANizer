"""Built-in room impulses: noise shaped by a decay time per frequency band."""
from __future__ import annotations

import math

import numpy as np

from sound.reverb.spec import BAND_EDGES_HZ, MAX_LENGTH_S, ReverbSpec

# amplitude falls 60 dB over one RT60: exp(-LN1000 * t / rt60)
_LN1000 = math.log(1000.0)
_ONSET_S = 0.004
_FADE_OUT_S = 0.05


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


def _channel(spec: ReverbSpec, sample_rate: int, n: int, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    t = np.arange(n) / sample_rate
    out = np.zeros(n)
    for noise, mult in zip(band_noise(n, sample_rate, rng), spec.band_mult):
        out += noise * np.exp(-_LN1000 * t / (spec.rt60_mid_s * mult))
    out *= 1.0 - np.exp(-t / _ONSET_S)
    fade = int(_FADE_OUT_S * sample_rate)
    if 0 < fade < n:
        out[-fade:] *= np.linspace(1.0, 0.0, fade)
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
        body = _channel(spec, sample_rate, n, spec.seed * 2 + side)
        channels.append(np.concatenate([np.zeros(pre), body]).astype(np.float32))
    return channels[0], channels[1]
