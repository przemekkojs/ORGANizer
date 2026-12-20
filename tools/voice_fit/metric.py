"""Spectral distances between a recorded and a synthesized steady note (numpy only)."""
from __future__ import annotations

import math

import numpy as np

PEAK_CENTS = 25.0
FLOOR_DB = -80.0


def avg_spectrum(x: np.ndarray, rate: int, f0: float, harmonics: int = 32) -> np.ndarray:
    """Amplitudes of harmonics 1..harmonics from a Hann-windowed, frame-averaged spectrum.

    Window = 8 periods (4 when the signal is shorter than 16), hop = half a window; each
    harmonic is the largest bin within +-25 cents of k*f0; a sine of amplitude A reads A.
    Harmonics at or above Nyquist are 0.
    """
    x = np.asarray(x, dtype=np.float64)
    period = rate / f0
    periods = 8 if len(x) >= 16 * period else 4
    win = int(math.ceil(periods * period))
    if len(x) < win:
        raise ValueError(f"signal of {len(x)} frames is shorter than the {win}-frame analysis window")
    nfft = 1 << int(math.ceil(math.log2(win * 4)))
    window = np.hanning(win)
    scale = 2.0 / window.sum()
    hop = max(1, win // 2)
    mags = np.zeros(nfft // 2 + 1)
    count = 0
    for start in range(0, len(x) - win + 1, hop):
        frame = x[start:start + win]
        mags += np.abs(np.fft.rfft((frame - frame.mean()) * window, nfft))
        count += 1
    mags *= scale / count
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


def spectral_convergence(ref: np.ndarray, syn: np.ndarray) -> float:
    """||ref - syn|| / ||ref|| on harmonic amplitude vectors."""
    norm = float(np.linalg.norm(ref))
    if norm == 0.0:
        raise ValueError("reference spectrum is silent")
    return float(np.linalg.norm(np.asarray(ref) - np.asarray(syn)) / norm)


def lsd(ref: np.ndarray, syn: np.ndarray) -> float:
    """RMS dB difference over the harmonics where either spectrum is above -80 dB of the reference peak."""
    ref, syn = np.asarray(ref, dtype=np.float64), np.asarray(syn, dtype=np.float64)
    floor = float(ref.max()) * 10.0 ** (FLOOR_DB / 20.0)
    keep = (ref > floor) | (syn > floor)
    if not keep.any():
        return 0.0
    a = 20.0 * np.log10(np.maximum(ref[keep], floor))
    b = 20.0 * np.log10(np.maximum(syn[keep], floor))
    return float(np.sqrt(np.mean((a - b) ** 2)))


def objective(ref: np.ndarray, syn: np.ndarray, lsd_weight: float = 0.02) -> float:
    return spectral_convergence(ref, syn) + lsd_weight * lsd(ref, syn)


def fit_gain(refs, syns) -> float:
    """One least-squares gain (dB) that scales every synthesized vector onto its reference."""
    r = np.concatenate([np.asarray(v, dtype=np.float64) for v in refs])
    s = np.concatenate([np.asarray(v, dtype=np.float64) for v in syns])
    denom = float(s @ s)
    if denom == 0.0:
        raise ValueError("synthesized spectra are silent")
    g = float(r @ s) / denom
    if g <= 0.0:
        raise ValueError("synthesized and reference spectra are uncorrelated")
    return 20.0 * math.log10(g)
