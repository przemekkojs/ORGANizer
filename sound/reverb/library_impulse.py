"""A library reverb as engine-ready arrays (engine process: uses numpy)."""
from __future__ import annotations

from pathlib import Path

import numpy as np

from voicelib.reverbs import ReverbLibrary
from voicelib.wav import UnsupportedAudio, read_frames, read_wav_info

MAX_SECONDS = 10.0
MIN_FRAMES = 64
# The tail below this fraction of the peak (-80 dB) is silence worth no CPU.
TAIL_FLOOR = 1e-4


def _resample(x: np.ndarray, source_rate: int, rate: int) -> np.ndarray:
    """FFT resampling (zero-pad or trim the spectrum)."""
    if source_rate == rate or len(x) < 2:
        return x
    n_new = max(int(round(len(x) * rate / source_rate)), 1)
    spectrum = np.fft.rfft(x)
    bins = n_new // 2 + 1
    resized = np.zeros(bins, dtype=spectrum.dtype)
    keep = min(bins, len(spectrum))
    resized[:keep] = spectrum[:keep]
    return np.fft.irfft(resized, n_new) * (n_new / len(x))


def load_library_impulse(library_root: Path, reverb_id: str, sample_rate: int):
    """``(left, right)`` float32 at ``sample_rate``, at most 10 s, tail trimmed,
    unit energy (like the built-in rooms); ``None`` if the reverb is missing or
    unreadable."""
    path = ReverbLibrary(library_root).impulse_path(reverb_id)
    if path is None:
        return None
    try:
        info = read_wav_info(path)
        frames = read_frames(path, info, 0, info.frames).astype(np.float64)
    except (OSError, UnsupportedAudio):
        return None
    left = frames[:, 0]
    right = frames[:, 1] if frames.shape[1] > 1 else left
    left, right = (_resample(c, info.sample_rate, sample_rate) for c in (left, right))
    limit = int(MAX_SECONDS * sample_rate)
    left, right = left[:limit], right[:limit]
    peak = float(max(np.abs(left).max(initial=0.0), np.abs(right).max(initial=0.0)))
    if peak <= 0.0 or not np.isfinite(peak):
        return None
    loud = np.flatnonzero((np.abs(left) > peak * TAIL_FLOOR) | (np.abs(right) > peak * TAIL_FLOOR))
    end = max(int(loud[-1]) + 1, MIN_FRAMES)
    left, right = left[:end], right[:end]
    energy = float(np.sqrt((np.sum(left * left) + np.sum(right * right)) / 2.0))
    scale = 1.0 / energy
    return (left * scale).astype(np.float32), (right * scale).astype(np.float32)
