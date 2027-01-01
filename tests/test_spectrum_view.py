import math

import pytest
from PySide6.QtWidgets import QApplication

from organizer.ui.widgets.spectrum_view import SpectrumView
from organizer.ui.widgets.stereo_meter import StereoMeter
from sound.treble import BANDS, FLOOR_DB


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_lines_follow_the_data(app):
    view = SpectrumView()
    assert view.lines() == ()
    view.set_data((-20.0,) * BANDS, ())
    assert view.lines() == ("dry",)
    view.set_data((-20.0,) * BANDS, (-40.0,) * BANDS)
    assert view.lines() == ("dry", "wet")
    view.resize(400, 160)
    view.grab()                 # paints without error
    view.clear()
    assert view.lines() == ()


def test_filter_curve(app):
    view = SpectrumView()
    view.set_filter(3000, 12.0, 48000)
    curve = view.curve()
    assert len(curve) == BANDS and curve[0] == pytest.approx(0.0, abs=0.1) and curve[-1] < -9
    view.set_filter(3000, 0.0, 48000)
    assert set(view.curve()) == {0.0}


def test_meter_floor_and_levels(app):
    meter = StereoMeter()
    assert meter.levels() == (-60.0, -60.0)
    meter.set_levels(0.0, 0.5)
    assert meter.levels() == (-60.0, pytest.approx(20 * math.log10(0.5)))
    meter.set_levels(float("nan"), 4.0)
    assert meter.levels() == (-60.0, 0.0)
    meter.resize(300, 30)
    meter.grab()
    meter.clear()
    assert meter.levels() == (-60.0, -60.0)
    assert FLOOR_DB == -90.0
