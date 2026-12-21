"""Perceptual features of a steady note: MFCC, ERB modulation depth, multi-scale STFT (numpy, scipy, librosa)."""
from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import librosa
import numpy as np
from scipy import fft as sfft
from scipy import signal

ANALYSIS_S = 1.5
LEVEL_RMS = 0.1
MFCC_COMPUTED = 20
MFCC_FIRST, MFCC_LAST = 1, 14  # coefficients 1..13
ERB_BANDS = 32
ERB_LOW_HZ = 60.0
ERB_HIGH_HZ = 14000.0
NYQUIST_FRACTION = 0.45  # bands above this fraction of the sample rate are dropped
ENV_RATE = 2000
ENV_SKIP_S = 0.05
MOD_EDGES_HZ = (2, 4, 8, 16, 32, 64, 128, 256, 500)
MOD_BANDS = len(MOD_EDGES_HZ) - 1
MOD_CLIP = 1.5
WEIGHT_POWER = 0.6
STFT_SIZES = (256, 1024, 4096)
MOD_NFFT = 8192
GAMMATONE_SPAN = 40.0  # bandwidths either side of a band centre; the response beyond is below -100 dB


@dataclass(frozen=True)
class Features:
    mfcc: np.ndarray                       # (13,)
    mod: np.ndarray                        # (ERB_BANDS, MOD_BANDS) modulation depth
    weights: np.ndarray                    # (ERB_BANDS,) sums to 1 (all zero for a silent signal)
    stft: tuple[np.ndarray, np.ndarray, np.ndarray]  # mean magnitude spectra for STFT_SIZES


def erb_centres(count: int = ERB_BANDS, low: float = ERB_LOW_HZ, high: float = ERB_HIGH_HZ) -> np.ndarray:
    scale = lambda f: 21.4 * np.log10(1.0 + 0.00437 * f)  # noqa: E731
    return (10.0 ** (np.linspace(scale(low), scale(high), count) / 21.4) - 1.0) / 0.00437


def _modulation(x: np.ndarray, rate: int) -> tuple[np.ndarray, np.ndarray]:
    mod = np.zeros((ERB_BANDS, MOD_BANDS))
    level = np.zeros(ERB_BANDS)
    n = sfft.next_fast_len(len(x) + rate // 5)  # 0.2 s of padding is far longer than any band's impulse response
    spectrum = sfft.fft(x, n) * 2.0
    freqs = np.arange(n // 2) * rate / n
    for b, fc in enumerate(erb_centres()):
        if fc >= NYQUIST_FRACTION * rate:
            continue
        bandwidth = 1.019 * 24.7 * (1.0 + 0.00437 * fc)
        lo = int(np.searchsorted(freqs, fc - GAMMATONE_SPAN * bandwidth))
        hi = int(np.searchsorted(freqs, fc + GAMMATONE_SPAN * bandwidth))
        pole = 1.0 / (1.0 + 1j * (freqs[lo:hi] - fc) / bandwidth)  # analytic band: positive frequencies only
        banded = np.zeros(n, dtype=np.complex128)
        banded[lo:hi] = spectrum[lo:hi] * (pole * pole) ** 2
        env = np.abs(sfft.ifft(banded))[: len(x)]
        env = signal.resample_poly(env[int(ENV_SKIP_S * rate):], ENV_RATE, rate)
        mean = float(env.mean())
        if mean <= 1e-12:
            continue
        w = np.hanning(len(env))
        power = np.abs(np.fft.rfft((env - mean) * w, MOD_NFFT)) ** 2 * 2.0 / (MOD_NFFT * float((w ** 2).sum()))
        fm = np.fft.rfftfreq(MOD_NFFT, 1.0 / ENV_RATE)
        for m, (lo, hi) in enumerate(zip(MOD_EDGES_HZ, MOD_EDGES_HZ[1:])):
            mod[b, m] = min(math.sqrt(power[(fm >= lo) & (fm < hi)].sum()) / mean, MOD_CLIP)
        level[b] = mean ** WEIGHT_POWER
    total = level.sum()
    return mod, (level / total if total > 0 else level)


def extract(x: np.ndarray, rate: int) -> Features:
    """Features of the first ``ANALYSIS_S`` seconds of ``x``, level-normalised to a fixed RMS."""
    x = np.asarray(x, dtype=np.float64)[: int(ANALYSIS_S * rate)]
    x = x - x.mean()
    rms = float(np.sqrt(np.mean(x * x)))
    if rms > 1e-12:
        x = x * (LEVEL_RMS / rms)
    mfcc = librosa.feature.mfcc(y=x.astype(np.float32), sr=rate, n_mfcc=MFCC_COMPUTED)[MFCC_FIRST:MFCC_LAST].mean(axis=1)
    spectra = []
    for size in STFT_SIZES:
        _, _, z = signal.stft(x, rate, nperseg=size, noverlap=3 * size // 4, boundary=None, padded=False)
        spectra.append(np.abs(z).mean(axis=1))
    mod, weights = _modulation(x, rate)
    return Features(mfcc.astype(np.float64), mod, weights, tuple(spectra))  # type: ignore[arg-type]


def average(items: Sequence[Features]) -> Features:
    """Elementwise mean of several notes' features."""
    if not items:
        raise ValueError("nothing to average")
    return Features(np.mean([f.mfcc for f in items], axis=0), np.mean([f.mod for f in items], axis=0),
                    np.mean([f.weights for f in items], axis=0),
                    tuple(np.mean([f.stft[i] for f in items], axis=0) for i in range(len(STFT_SIZES))))  # type: ignore[arg-type]


def interharmonic_db(x: np.ndarray, rate: int, f0: float) -> float:
    """Median over harmonics 1..16 of the power between harmonics k and k+1 over the power at harmonic k, in dB."""
    n = min(len(x), 1 << 17)
    seg = np.asarray(x[:n], dtype=np.float64)
    power = np.abs(np.fft.rfft((seg - seg.mean()) * np.hanning(n))) ** 2
    freqs = np.fft.rfftfreq(n, 1.0 / rate)
    ratios = []
    for k in range(1, 17):
        if (k + 0.75) * f0 >= NYQUIST_FRACTION * rate:
            break
        line = power[(freqs >= (k - 0.25) * f0) & (freqs < (k + 0.25) * f0)].sum()
        between = power[(freqs >= (k + 0.25) * f0) & (freqs < (k + 0.75) * f0)].sum()
        if line > 0.0:
            ratios.append(between / line)
    if not ratios:
        return -120.0
    return float(max(10.0 * math.log10(max(float(np.median(ratios)), 1e-12)), -120.0))
