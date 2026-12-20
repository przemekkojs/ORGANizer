"""Swell / Crescendo cards: device + CC on one row, the three output options on one row."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QSpinBox  # noqa: E402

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
