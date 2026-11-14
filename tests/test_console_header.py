"""Console keyboard header: [<] name SLIDER [>] with the keyboard's swell."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import QLabel, QPushButton, QSlider, QWidget  # noqa: E402

from tests.test_console_tab import close, make_window  # noqa: E402


@pytest.fixture
def env(tmp_path):
    def populate(organ):
        great = organ.add_keyboard("Great", "Manual", "great")
        organ.add_keyboard("Swell", "Manual", "swell")
        organ.add_voice(great.object_id, "Principal 8")
        organ.add_controller("Swell", "Great Box", "great")
        organ.add_controller("Swell", "Free Box", "other")
        organ.set_keyboard_swell(great.object_id, organ.state.swells[0].object_id)

    window, organ, midi = make_window(tmp_path, populate)
    window.tab_widget.setCurrentWidget(window.console_page)
    window._console_build()
    yield window, organ, midi
    close(window, midi)


def _header_names(window, keyboard):
    group = window.findChildren(QWidget, f"console-group-{keyboard.object_id}")[-1]
    header = group.layout().itemAt(0).layout()
    result = []
    for index in range(header.count()):
        widget = header.itemAt(index).widget()
        result.append(widget.objectName() if widget else None)
    return result


def test_assigned_swell_slider_sits_between_name_and_next(env):
    window, organ, _ = env
    great, other = organ.state.keyboards
    assert _header_names(window, great) == [
        "console-group-prev",
        "console-group-name",
        f"console-group-swell-{great.object_id}",
        "console-group-next",
    ]
    assert _header_names(window, other) == [
        "console-group-prev", "console-group-name", "console-group-next",
    ]


def test_assigned_swell_has_no_cell_at_the_bottom(env):
    window, organ, _ = env
    bottom = window.findChildren(QWidget, "console-bottom")[-1]
    titles = [label.text() for label in bottom.findChildren(QLabel)]
    assert "Great Box" not in titles
    assert "Free Box" in titles


def test_header_slider_drives_the_swell(env):
    window, organ, _ = env
    great = organ.state.keyboards[0]
    swell = organ.state.swells[0]
    slider = window.findChildren(QSlider, f"console-group-swell-{great.object_id}")[-1]
    assert (slider.minimum(), slider.maximum()) == (0, 127)
    slider.setValue(77)
    assert swell.value == 77


def test_update_states_moves_the_header_slider(env):
    window, organ, _ = env
    great = organ.state.keyboards[0]
    swell = organ.state.swells[0]
    swell.value = 33
    window._console_update_states()
    slider = window.findChildren(QSlider, f"console-group-swell-{great.object_id}")[-1]
    assert slider.value() == 33


def test_arrow_buttons_have_icons_and_no_text(env):
    window, organ, _ = env
    for name in ("console-group-prev", "console-group-next"):
        for button in window.findChildren(QPushButton, name):
            assert button.text() == ""
            assert not button.icon().isNull()


def test_inactive_swell_disables_its_header_slider(env):
    window, organ, _ = env
    great = organ.state.keyboards[0]
    swell = organ.state.swells[0]
    slider = window.findChildren(QSlider, f"console-group-swell-{great.object_id}")[-1]
    assert slider.isEnabled()
    swell.active = False
    window._console_update_states()
    assert not slider.isEnabled()
    assert "inactive" in slider.toolTip().lower()
    swell.active = True
    window._console_update_states()
    assert slider.isEnabled()
