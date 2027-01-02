"""Swell / Crescendo cards: device + CC on one row, the three output options on one row."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication, QCheckBox, QComboBox, QSlider, QSpinBox, QWidget,
)

from tests.test_console_tab import close, make_window  # noqa: E402


@pytest.fixture
def env(tmp_path):
    def populate(organ):
        organ.add_keyboard("Great", "Manual", "great")
        organ.add_controller("Swell", "Swell A", "great")

    window, organ, midi = make_window(tmp_path, populate)
    window.resize(1200, 800)
    window.show()
    window.tab_widget.setCurrentIndex(
        next(i for i in range(window.tab_widget.count())
             if window.tab_widget.tabText(i) == "Swells")
    )
    QApplication.processEvents()
    yield window, organ, midi
    close(window, midi)


def _last(window, cls, name):
    # Re-rendered cards are deleted later: the newest widget is the live one.
    return window.findChildren(cls, name)[-1]


def test_device_and_cc_share_one_row(env):
    window, _, _ = env
    device = _last(window, QComboBox, "controller-device")
    cc = _last(window, QSpinBox, "controller-cc")
    centre = lambda w: w.mapTo(window, w.rect().center())  # noqa: E731
    assert abs(centre(device).y() - centre(cc).y()) <= 2
    assert centre(cc).x() > centre(device).x()


def test_output_options_share_one_row_with_short_labels(env):
    window, organ, _ = env
    boxes = {
        name: _last(window, QCheckBox, name)
        for name in (
            "controller-active", "controller-inverted", "controller-host-confirms"
        )
    }
    assert [boxes[n].text() for n in boxes] == [
        "Send OUT", "Invert MIDI Value", "Host confirmation"
    ]
    ys = {b.mapTo(window, b.rect().topLeft()).y() for b in boxes.values()}
    assert len(ys) == 1


@pytest.mark.parametrize("name,field", [
    ("controller-active", "active"),
    ("controller-inverted", "inverted"),
    ("controller-host-confirms", "host_confirms"),
])
def test_each_option_updates_the_controller(env, name, field):
    window, organ, _ = env
    swell = organ.state.swells[0]
    before = getattr(swell, field)
    _last(window, QCheckBox, name).setChecked(not before)
    QApplication.processEvents()
    assert getattr(organ.state.swells[0], field) is (not before)


def test_swell_card_shows_the_curve_beside_the_settings(env):
    window, _, _ = env
    curve = _last(window, QWidget, "swell-curve")
    device = _last(window, QComboBox, "controller-device")
    left = lambda w: w.mapTo(window, w.rect().topLeft()).x()  # noqa: E731
    assert left(curve) > left(device)
    assert curve.curve() == (12.0, "quadratic")
    assert curve.value() is None
    assert not curve.grab().isNull()


def test_swell_depth_and_shape_change_the_model_and_the_curve(env):
    window, organ, _ = env
    shape = _last(window, QComboBox, "swell-shape")
    shape.setCurrentIndex(shape.findData("linear"))
    _last(window, QSlider, "swell-depth").setValue(30)
    swell = organ.state.swells[0]
    assert (swell.swell_depth_db, swell.swell_shape) == (30.0, "linear")
    assert _last(window, QWidget, "swell-curve").curve() == (30.0, "linear")


def test_the_dot_follows_the_pedal(env):
    window, organ, _ = env
    # The pedal of a device without MIDI OUT applies at once; a slider move
    # would wait for the host's confirmation.
    window._midi_message_received("great", [0xB0, 11, 40])
    assert _last(window, QWidget, "swell-curve").value() == 40
