"""Measure the harmonic content of recorded pipes: CSV, plot, mixture rank ratios."""
from __future__ import annotations

import csv
import math
from pathlib import Path

import numpy as np

from tools.voice_fit.metric import avg_spectrum
from tools.voice_fit.samples import Sample, discover, load_sample

HARMONICS = 32
MAX_ANALYSIS_S = 3.0


def steady_signal(sample: Sample) -> np.ndarray:
    x = sample.mono[sample.steady]
    return x[: int(MAX_ANALYSIS_S * sample.rate)]


def energy_above(x: np.ndarray, rate: int, f0: float, harmonics: int = HARMONICS) -> float:
    """dB of the power above harmonic ``harmonics`` relative to the power in harmonics 1..harmonics."""
    n = min(len(x), 1 << 17)
    seg = np.asarray(x[:n], dtype=np.float64)
    power = np.abs(np.fft.rfft((seg - seg.mean()) * np.hanning(n))) ** 2
    freqs = np.fft.rfftfreq(n, 1.0 / rate)
    cut = (harmonics + 0.5) * f0
    above = power[freqs > cut].sum()
    below = power[(freqs > 0.5 * f0) & (freqs <= cut)].sum()
    if below <= 0.0:
        return -120.0
    return float(10.0 * math.log10(max(above / below, 1e-12)))


def _db(values: np.ndarray, ref: float) -> np.ndarray:
    return 20.0 * np.log10(np.maximum(values, 1e-12) / max(ref, 1e-12))


def measure_type(root: Path, voice_type: str, out: Path) -> Path:
    """Write ``<out>/<type>-harmonics.csv`` and ``.png``; returns the CSV path."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    rows, curves = [], []
    for path in discover(root, voice_type):
        midi = int(path.name[:3])
        try:
            s = load_sample(path, voice_type)
        except ValueError as exc:
            rows.append([midi, "", *[""] * HARMONICS, "", f"REJECTED: {exc}"])
            continue
        amps = avg_spectrum(steady_signal(s), s.rate, s.f0, HARMONICS)
        db = _db(amps, amps[0])
        rows.append([midi, f"{s.f0:.3f}", *[f"{v:.2f}" for v in db],
                     f"{energy_above(steady_signal(s), s.rate, s.f0):.1f}", "; ".join(s.warnings)])
        curves.append((midi, db))
    csv_path = out / f"{voice_type}-harmonics.csv"
    with open(csv_path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["midi", "f0", *[f"h{n}" for n in range(1, HARMONICS + 1)], "above_h32_db", "warnings"])
        w.writerows(rows)
    _plot(curves, voice_type, out / f"{voice_type}-harmonics.png")
    return csv_path


def _plot(curves, voice_type: str, path: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, (left, right) = plt.subplots(1, 2, figsize=(13, 5))
    if curves:
        cmap = plt.get_cmap("viridis")
        lo, hi = min(m for m, _ in curves), max(m for m, _ in curves)
        for midi, db in curves:
            left.plot(range(1, HARMONICS + 1), db, color=cmap((midi - lo) / max(1, hi - lo)), lw=0.8)
        midis = [m for m, _ in curves]
        for h in (2, 3, 4, 6, 8, 12, 16):
            right.plot(midis, [db[h - 1] for _, db in curves], marker=".", lw=0.8, label=f"h{h}")
        right.legend(fontsize=7, ncol=2)
    left.set(title=f"{voice_type}: harmonic level per note (dark = low, yellow = high)",
             xlabel="harmonic", ylabel="dB re h1", ylim=(-80, 20))
    right.set(title="level vs pitch", xlabel="MIDI note", ylabel="dB re h1", ylim=(-80, 20))
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    plt.close(fig)


def mixture_ratios(sample: Sample, max_ranks: int = 8) -> list[float]:
    """Frequency ratios (to the lowest) of the strongest spectral peaks, merged within 10 cents."""
    x = steady_signal(sample)[: 1 << 18]
    n = len(x)
    mag = np.abs(np.fft.rfft((x - x.mean()) * np.hanning(n), n * 2))
    bin_hz = sample.rate / (n * 2)
    peak = (mag[1:-1] > mag[:-2]) & (mag[1:-1] >= mag[2:]) & (mag[1:-1] > 0.1 * mag.max())
    found = []
    for i in np.nonzero(peak)[0] + 1:
        a, b, c = mag[i - 1], mag[i], mag[i + 1]
        denom = a - 2 * b + c
        shift = 0.5 * (a - c) / denom if denom else 0.0
        found.append(((i + shift) * bin_hz, b))
    found.sort(key=lambda t: -t[1])
    kept: list[tuple[float, float]] = []
    for f, m in found:
        if all(abs(1200.0 * math.log2(f / g)) > 10.0 for g, _ in kept):
            kept.append((f, m))
        if len(kept) == max_ranks:
            break
    freqs = sorted(f for f, _ in kept)
    return [f / freqs[0] for f in freqs] if freqs else []
