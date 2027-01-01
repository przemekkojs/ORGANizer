"""The analysis of the engine's tap (sound process only: numpy)."""
from __future__ import annotations

import numpy as np

from sound.treble import BANDS, FLOOR_DB, band_frequencies

FFT_SIZE = 4096
TAP_COLUMNS = 4     # dry, wet, output left, output right


class Analyzer:
    """Feed it tapped frames; ask for the bands of a column and the peaks."""

    def __init__(self, sample_rate: int) -> None:
        self.sample_rate = int(sample_rate)
        self._window = np.hanning(FFT_SIZE)
        self._scale = 2.0 / self._window.sum()      # a full-scale sine reads 1
        centres = np.array(band_frequencies())
        half = np.sqrt(centres[1] / centres[0])
        bin_hz = self.sample_rate / FFT_SIZE
        top = FFT_SIZE // 2
        # Each band takes the loudest bin inside it; a band narrower than a bin
        # takes the nearest one.
        self._slices = []
        for centre in centres:
            low = int(np.ceil(centre / half / bin_hz))
            high = int(centre * half / bin_hz) + 1
            if high <= low:
                low = int(round(centre / bin_hz))
                high = low + 1
            self._slices.append((min(low, top), min(high, top + 1)))
        self.reset()

    def reset(self) -> None:
        self._history = np.zeros((FFT_SIZE, 2))
        self._peaks = [0.0, 0.0]

    def push(self, frames: np.ndarray) -> None:
        if not len(frames):
            return
        recent = frames[-FFT_SIZE:]
        self._history = np.concatenate((self._history[len(recent):], recent[:, :2]))
        for side in (0, 1):
            peak = float(np.max(np.abs(frames[:, 2 + side])))
            if np.isfinite(peak):
                self._peaks[side] = max(self._peaks[side], peak)

    def bands(self, column: int) -> tuple[float, ...]:
        samples = np.nan_to_num(self._history[:, column])
        spectrum = np.abs(np.fft.rfft(samples * self._window)) * self._scale
        levels = np.array([spectrum[low:high].max() for low, high in self._slices])
        floor = 10.0 ** (FLOOR_DB / 20.0)
        return tuple(float(v) for v in 20.0 * np.log10(np.maximum(levels, floor)))

    def peaks(self) -> tuple[float, float]:
        """The loudest samples since the last call."""
        left, right = self._peaks
        self._peaks = [0.0, 0.0]
        return left, right


def silence() -> tuple[float, ...]:
    return (FLOOR_DB,) * BANDS
