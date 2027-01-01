import math

import numpy as np

from sound.spectrum import Analyzer, silence
from sound.treble import BANDS, FLOOR_DB, band_frequencies


def frames(freq=1000.0, n=4800, sr=48000):
    out = np.zeros((n, 4), np.float32)
    out[:, 0] = np.sin(2 * math.pi * freq * np.arange(n) / sr)
    out[:, 2] = 0.5 * out[:, 0]
    return out


def test_bands_are_logarithmic():
    f = band_frequencies()
    assert len(f) == BANDS and f[0] == 30.0 and math.isclose(f[-1], 16000.0)


def test_sine_peaks_in_its_band():
    analyzer = Analyzer(48000)
    analyzer.push(frames())
    bands = analyzer.bands(0)
    top = int(np.argmax(bands))
    assert abs(math.log2(band_frequencies()[top] / 1000.0)) < 0.1
    assert abs(bands[top]) < 1.5
    left, right = analyzer.peaks()
    assert math.isclose(left, 0.5, abs_tol=1e-3) and right == 0.0
    assert analyzer.peaks() == (0.0, 0.0)


def test_silence_is_the_floor():
    analyzer = Analyzer(48000)
    analyzer.push(np.zeros((256, 4), np.float32))
    assert analyzer.bands(0) == analyzer.bands(1) == silence() == (FLOOR_DB,) * BANDS
