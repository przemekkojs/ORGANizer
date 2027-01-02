"""Swell and tremolo curves."""
import math
import subprocess
import sys
from pathlib import Path

import pytest

from sound.expression import (DEFAULT_SWELL_SHAPE, OPEN_SWELL, SWELL_SHAPES,
                              swell_curve, swell_params)

ROOT = Path(__file__).resolve().parents[2]


def test_open_and_missing_values_are_open():
    assert swell_params(None) == swell_params(127) == OPEN_SWELL
    assert (OPEN_SWELL.gain, OPEN_SWELL.cutoff_hz, OPEN_SWELL.wet) == (1.0, 20000.0, 0.0)


def test_closed_swell_is_minus_12_db_by_default():
    p = swell_params(0)
    assert p.gain == pytest.approx(10 ** (-12 / 20))
    assert p.cutoff_hz == pytest.approx(math.sqrt(20000 * 1500))
    assert p.wet == 1.0


def test_depth_sets_attenuation_and_cutoff():
    assert swell_params(0, 24).cutoff_hz == pytest.approx(1500)
    assert 20 * math.log10(swell_params(0, 24).gain) == pytest.approx(-24)
    assert swell_params(0, 0).gain == 1
    assert swell_params(0, 48).cutoff_hz == 800


@pytest.mark.parametrize("shape", SWELL_SHAPES)
def test_every_shape_rises_from_zero_to_one(shape):
    values = [swell_curve(shape, i / 127) for i in range(128)]
    assert values[0] == 0
    assert values[-1] == pytest.approx(1)
    assert all(high > low for low, high in zip(values, values[1:]))


def test_default_shape_is_quadratic():
    assert DEFAULT_SWELL_SHAPE == "quadratic"
    assert swell_curve("quadratic", 0.5) == 0.75
    assert swell_params(64, 24, "linear").gain < swell_params(64, 24).gain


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
