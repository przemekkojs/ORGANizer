"""Spectral distances between a recorded and a synthesized steady note (numpy only)."""
from __future__ import annotations

import math

import numpy as np

from sound.fit.spectrum import PEAK_CENTS, avg_spectrum

FLOOR_DB = -80.0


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
