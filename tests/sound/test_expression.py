"""Swell and tremolo curves."""
import math
import subprocess
import sys
from pathlib import Path

import pytest

from sound.expression import OPEN_SWELL, swell_params

ROOT = Path(__file__).resolve().parents[2]


def test_open_and_missing_values_are_open():
    assert swell_params(None) == swell_params(127) == OPEN_SWELL
    assert (OPEN_SWELL.gain, OPEN_SWELL.cutoff_hz, OPEN_SWELL.wet) == (1.0, 20000.0, 0.0)


def test_closed_swell_is_minus_24_db_and_dark():
    p = swell_params(0)
    assert 20 * math.log10(p.gain) == pytest.approx(-24, abs=1e-9)
    assert p.cutoff_hz == 1500
    assert p.wet == 1.0


def test_swell_curve_is_monotonic():
    params = [swell_params(v) for v in range(127)]
    for low, high in zip(params, params[1:]):
        assert high.gain > low.gain and high.cutoff_hz > low.cutoff_hz


def test_out_of_range_values_are_clamped():
    assert swell_params(-5) == swell_params(0)
    assert swell_params(300) == OPEN_SWELL


def test_expression_is_numpy_free():
    code = "import sys, sound.expression; assert 'numpy' not in sys.modules"
    subprocess.run([sys.executable, "-c", code], cwd=ROOT, check=True)
