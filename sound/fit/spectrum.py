"""Harmonic amplitudes and the energy between harmonics of a steady note (numpy only)."""
from __future__ import annotations

import math

import numpy as np

PEAK_CENTS = 25.0
_FLOOR_PERIODS = 16       # window of the between-harmonics analysis (less if the signal is shorter)
_BETWEEN = 0.25           # a bin this far (in f0) from every harmonic is not part of one


def _mean_spectrum(x: np.ndarray, win: int, nfft: int) -> np.ndarray:
    """Frame-averaged magnitudes of a Hann-windowed spectrum; a sine of amplitude A reads A."""
    window = np.hanning(win)
    scale = 2.0 / window.sum()
    hop = max(1, win // 2)
    mags = np.zeros(nfft // 2 + 1)
    count = 0
    for start in range(0, len(x) - win + 1, hop):
        frame = x[start:start + win]
        mags += np.abs(np.fft.rfft((frame - frame.mean()) * window, nfft))
        count += 1
    return mags * (scale / count)


def _nfft(win: int) -> int:
    return 1 << int(math.ceil(math.log2(win * 4)))


def avg_spectrum(x: np.ndarray, rate: int, f0: float, harmonics: int = 32) -> np.ndarray:
    """Amplitudes of harmonics 1..harmonics from a Hann-windowed, frame-averaged spectrum.

    Window = 8 periods (4 when the signal is shorter than 16), hop = half a window; each
    harmonic is the largest bin within +-25 cents of k*f0.
    Harmonics at or above Nyquist are 0.
    """
    x = np.asarray(x, dtype=np.float64)
    period = rate / f0
    periods = 8 if len(x) >= 16 * period else 4
    win = int(math.ceil(periods * period))
    if len(x) < win:
        raise ValueError(f"signal of {len(x)} frames is shorter than the {win}-frame analysis window")
    nfft = _nfft(win)
    mags = _mean_spectrum(x, win, nfft)
    bin_hz = rate / nfft
    out = np.zeros(harmonics)
    ratio = 2.0 ** (PEAK_CENTS / 1200.0)
    for k in range(1, harmonics + 1):
        f = k * f0
        if f * ratio >= rate / 2:
            break
        lo = max(0, int(math.floor(f / ratio / bin_hz)))
        hi = int(math.ceil(f * ratio / bin_hz)) + 1
        out[k - 1] = mags[lo:hi].max()
    return out


def between_harmonics(x: np.ndarray, rate: int, f0: float, band: tuple[float, float],
                      harmonics: int = 32) -> tuple[np.ndarray, np.ndarray, float, float]:
    """``(floor, peaks, noise, total)``: per harmonic the median amplitude of the bins next
    to it that belong to no harmonic, and the largest bin within +-25 cents of it (both from
    one spectrum, so their ratio tells a tone from noise); the power of the between bins
    inside ``band`` (Hz); all power."""
    x = np.asarray(x, dtype=np.float64)
    win = min(len(x), int(math.ceil(_FLOOR_PERIODS * rate / f0)))
    nfft = _nfft(win)
    mags = _mean_spectrum(x, win, nfft)
    place = np.arange(len(mags)) * (rate / nfft) / f0  # each bin's position in harmonics
    between = np.abs(place - np.round(place)) >= _BETWEEN
    between &= place >= 0.5
    power = mags ** 2
    total = float(power[place >= 0.5].sum())
    inside = between & (place * f0 >= band[0]) & (place * f0 <= band[1])
    noise = float(power[inside].sum())
    floor = np.zeros(harmonics)
    peaks = np.zeros(harmonics)
    spread = 2.0 ** (PEAK_CENTS / 1200.0)
    for k in range(1, harmonics + 1):
        lo = int(math.floor(k / spread * f0 * nfft / rate))
        hi = int(math.ceil(k * spread * f0 * nfft / rate)) + 1
        if k * f0 * spread < rate / 2:
            peaks[k - 1] = mags[lo:hi].max()
        near = between & (np.abs(place - k) < 1.0)
        if near.any():
            floor[k - 1] = float(np.median(mags[near]))
    return floor, peaks, noise, total
