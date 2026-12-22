"""Keyboards tab: each keyboard card can pick the swell shown in its Console header."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import QComboBox  # noqa: E402

from tests.test_console_tab import close, make_window  # noqa: E402


@pytest.fixture
def env(tmp_path):
    def populate(organ):
        organ.add_keyboard("Great", "Manual", "great")
        organ.add_controller("Swell", "Swell A", "great")
        organ.add_controller("Swell", "Swell B", "great")

    window, organ, midi = make_window(tmp_path, populate)
    yield window, organ, midi
    close(window, midi)


def _combo(window) -> QComboBox:
    # Re-rendered cards are deleted later: the newest combo is the live one.
    combos = window.findChildren(QComboBox, "keyboard-swell")
    return combos[-1] if combos else None


def test_keyboard_card_has_swell_combo(env):
    window, organ, _ = env
    combo = _combo(window)
    assert combo is not None
    assert [combo.itemText(i) for i in range(combo.count())] == [
        "None", "Swell A", "Swell B",
    ]
    assert combo.currentData() is None


def test_choosing_a_swell_assigns_it(env):
    window, organ, _ = env
    second = organ.state.swells[1]
    combo = _combo(window)
    combo.setCurrentIndex(combo.findData(second.object_id))
    assert organ.state.keyboards[0].swell_id == second.object_id
    # The card is re-rendered and still shows the choice.
    assert _combo(window).currentData() == second.object_id


def test_choosing_none_clears_it(env):
    window, organ, _ = env
    first = organ.state.swells[0]
    _combo(window).setCurrentIndex(_combo(window).findData(first.object_id))
    assert organ.state.keyboards[0].swell_id == first.object_id
    _combo(window).setCurrentIndex(0)
    assert organ.state.keyboards[0].swell_id is None


def test_device_and_swell_combos_share_one_row(env):
    from PySide6.QtWidgets import QApplication

    from organizer.ui.widgets.device_combo import DeviceComboBox

    window, _, _ = env
    window.resize(1200, 800)
    window.show()
    window.tab_widget.setCurrentIndex(1)  # Keyboards
    QApplication.processEvents()
    swell = _combo(window)
    device = [c for c in window.findChildren(DeviceComboBox)
              if c.parent() is swell.parent()]
    assert device, "device combo missing"
    centre = lambda w: w.mapTo(window, w.rect().center())  # noqa: E731
    assert abs(centre(device[-1]).y() - centre(swell).y()) <= 2
    assert centre(swell).x() > centre(device[-1]).x()


def test_coupler_rows_have_only_the_user_toggle(env):
    from PySide6.QtWidgets import QCheckBox, QGroupBox

    window, organ, _ = env
    groups = window.findChildren(QGroupBox)
    coupler_groups = [g for g in groups if g.objectName().startswith("coupler-group-")]
    for group in coupler_groups:
        texts = [b.text() for b in group.findChildren(QCheckBox)]
        assert "Crescendo" not in texts and "General" not in texts
    assert not hasattr(window, "_crescendo_coupler_toggles")
    assert not hasattr(window, "_general_coupler_toggles")
