"""Find where a mixture's rank set shifts (breaks) and the ranks of each segment.

Pipeline: strength_map (notes x harmonics, dB) -> segment (change points) -> segment_ranks
(NNLS over integer-harmonic combs). Offline tool, numpy and scipy only.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.optimize import nnls

from tools.voice_fit import metric, render

HARMONICS = 32
TAPER_FRACTION = 0.4  # harmonics above this fraction of the sample rate are not read
FLOOR = 1e-9
NOISE_FLOOR = 1.0  # dB rms per harmonic assumed even for noise-free input


def strength_map(samples) -> tuple[np.ndarray, np.ndarray]:
    """(notes ascending, dB map (n, 32)): harmonics of the 8' key, 0 dB = the note's strongest.

    Harmonics above ``TAPER_FRACTION`` of the sample rate are NaN.
    """
    ordered = sorted(samples, key=lambda s: s.midi)
    notes = np.array([s.midi for s in ordered], dtype=int)
    rows = np.full((len(ordered), HARMONICS), np.nan)
    for i, s in enumerate(ordered):
        key = render.analysis_f0(s)
        amps = metric.avg_spectrum(s.mono[s.steady], s.rate, key, HARMONICS)
        valid = np.arange(1, HARMONICS + 1) * key <= TAPER_FRACTION * s.rate
        db = 20.0 * np.log10(np.maximum(amps, FLOOR) / max(amps[valid].max(), FLOOR))
        rows[i, valid] = db[valid]
    return notes, rows


def _centered(dbmap: np.ndarray) -> np.ndarray:
    return dbmap - np.nanmean(dbmap, axis=1, keepdims=True)


def _cost(rows: np.ndarray) -> float:
    """Squared distance of each row to the segment's per-harmonic median profile."""
    profile = np.nanmedian(rows, axis=0)
    diff = rows - profile
    return float(np.nansum(diff * diff))


def default_penalty(rows: np.ndarray) -> float:
    """2 x the per-row noise energy x log(n rows) (BIC-like).

    Noise energy is half the median squared distance between adjacent level-removed rows:
    neighbours in one segment differ by noise only, and the few breaks do not move a median.
    Floored at 1 dB rms per harmonic so noise-free input does not split on rounding.
    """
    if len(rows) < 2:
        return 0.0
    step = np.nansum((rows[1:] - rows[:-1]) ** 2, axis=1)
    noise = max(float(np.median(step)), NOISE_FLOOR * 2.0 * HARMONICS)
    return 2.0 * 0.5 * noise * float(np.log(max(len(rows), 2)))


def segment(notes: np.ndarray, dbmap: np.ndarray, min_len: int = 6,
            penalty: float | None = None) -> list[tuple[int, int]]:
    """Split the notes into segments of one rank set: [(first note, last note), ...].

    Dynamic programming over row positions; segment cost = squared distance of the
    level-removed rows to the segment's median profile; each extra segment costs ``penalty``
    (default ``default_penalty``, from adjacent-row noise). Segments hold at least ``min_len`` rows (notes present).
    """
    rows = _centered(np.asarray(dbmap, dtype=float))
    n = len(rows)
    if penalty is None:
        penalty = default_penalty(rows)
    if n < 2 * min_len:
        return [(int(notes[0]), int(notes[-1]))]
    best = [0.0] + [np.inf] * n
    back = [0] * (n + 1)
    for j in range(min_len, n + 1):
        for i in range(0, j - min_len + 1):
            if i != 0 and i < min_len:
                continue
            c = best[i] + _cost(rows[i:j]) + (penalty if i else 0.0)
            if c < best[j]:
                best[j], back[j] = c, i
    cuts, j = [], n
    while j > 0:
        cuts.append((back[j], j))
        j = back[j]
    return [(int(notes[a]), int(notes[b - 1])) for a, b in reversed(cuts)]


@dataclass(frozen=True)
class Segment:
    first: int
    last: int
    ranks: tuple[int, ...]  # harmonic numbers of the 8' key


def segment_ranks(notes: np.ndarray, dbmap: np.ndarray, span: tuple[int, int],
                  max_rank: int = HARMONICS, keep: float = 0.25) -> tuple[int, ...]:
    """Ranks of one segment: NNLS of its pooled median power profile over rank combs.

    A rank r is a comb on harmonics h = r, 2r, ... with power weight (h/r)**-3. Ranks whose
    amplitude is at least ``keep`` of the strongest are returned, sorted.
    """
    mask = (notes >= span[0]) & (notes <= span[1])
    profile = np.nanmedian(np.asarray(dbmap)[mask], axis=0)
    valid = ~np.isnan(profile)
    power = 10.0 ** (profile / 10.0)
    cols = []
    for r in range(1, max_rank + 1):
        col = np.zeros(HARMONICS)
        for h in range(r, HARMONICS + 1, r):
            col[h - 1] = (h / r) ** -3.0
        cols.append(col)
    a = np.stack(cols, axis=1)
    x, _ = nnls(a[valid], power[valid])
    amp = np.sqrt(x)
    if amp.max() <= 0:
        return ()
    return tuple(r for r, v in zip(range(1, max_rank + 1), amp) if v >= keep * amp.max())


def detect(samples, min_len: int = 6, penalty: float | None = None) -> list[Segment]:
    """Strength map -> segments -> ranks, for one stop's samples."""
    notes, dbmap = strength_map(samples)
    return [Segment(a, b, segment_ranks(notes, dbmap, (a, b)))
            for a, b in segment(notes, dbmap, min_len, penalty)]
