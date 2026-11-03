"""Console tab tests (offscreen Qt)."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from organizer.services.midi_service import MidiService  # noqa: E402
from organizer.services.organ_service import OrganService  # noqa: E402
from organizer.ui.main_window import MainWindow  # noqa: E402
from tests.fakes import FakeRtMidi  # noqa: E402


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def make_window(tmp_path, populate=None):
    _app()
    organ = OrganService(tmp_path / "organizer.json")
    midi = MidiService(
        organ,
        rtmidi_module=FakeRtMidi(["Device", "ORGANizer-Input", "ORGANizer-Output"]),
    )
    organ.create_empty_profile("Smoke")
    if populate:
        populate(organ)
    window = MainWindow(organ, midi)
    return window, organ, midi


def close(window, midi):
    window._message_timer.stop()
    window.close()
    midi.shutdown()


@pytest.fixture
def env(tmp_path):
    def populate(organ):
        great = organ.add_keyboard("Great", "Manual", "great")
        swell = organ.add_keyboard("Swell", "Manual", "swell")
        organ.add_voice(great.object_id, "Principal 8")
        organ.add_voice(swell.object_id, "Gedackt 8")
        organ.create_general("Tutti")

    window, organ, midi = make_window(tmp_path, populate)
    yield window, organ, midi
    close(window, midi)


def test_tab_count_still_8(env):
    window, _, _ = env
    assert window.tab_widget.count() == 8


def test_render_all_skips_widgets_while_console_active(env):
    window, _, midi = env
    calls = {"voices": 0, "routes": 0}
    window._render_voices = lambda: calls.__setitem__("voices", calls["voices"] + 1)
    original = midi.refresh_engine_routes
    midi.refresh_engine_routes = lambda: (
        calls.__setitem__("routes", calls["routes"] + 1), original()
    )[1]
    window.tab_widget.setCurrentWidget(window.console_page)
    assert window._console_active()
    window._render_all()
    assert calls["voices"] == 0
    assert calls["routes"] >= 1
    assert window._widgets_stale is True


def test_leaving_console_renders_stale_widgets(env):
    window, _, _ = env
    count = {"n": 0}
    window._render_voices = lambda: count.__setitem__("n", count["n"] + 1)
    window.tab_widget.setCurrentWidget(window.console_page)
    window._render_all()
    assert count["n"] == 0
    window.tab_widget.setCurrentIndex(0)
    assert count["n"] == 1
    assert window._widgets_stale is False


from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from organizer.ui.widgets.console_toggle import ConsoleToggle, IndicatorRow  # noqa: E402


def test_indicator_count_and_order():
    _app()
    row = IndicatorRow(2)
    names = [i.objectName() for i in row.indicators]
    assert names == [
        "indicator-reed", "indicator-mixture", "indicator-crescendo",
        "indicator-general-0", "indicator-general-1",
    ]


def test_indicators_have_no_text():
    _app()
    from PySide6.QtWidgets import QLabel
    row = IndicatorRow(3)
    assert not row.findChildren(QLabel)
    assert not hasattr(row.reed, "text")


def test_indicators_ignore_clicks():
    _app()
    toggle = ConsoleToggle("X", "voice", 1)
    toggle.set_scale(100, 100)
    toggle.show()
    got = []
    toggle.clicked_toggle.connect(lambda: got.append(1))
    ind = toggle.indicators.reed
    assert ind.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    centre = ind.mapTo(toggle, ind.rect().center())
    QTest.mouseClick(ind, Qt.MouseButton.LeftButton)
    assert not ind.isChecked()
    toggle.indicators.set_states(True, False, False, [False])
    assert toggle.indicators.reed.isChecked()
    assert centre is not None


def test_toggle_click_emits_once():
    _app()
    toggle = ConsoleToggle("Principal", "voice", 0)
    toggle.set_scale(90, 90)
    toggle.show()
    got = []
    toggle.clicked_toggle.connect(lambda: got.append(1))
    QTest.mouseClick(toggle, Qt.MouseButton.LeftButton, pos=QPoint(45, 60))
    assert got == [1]


def test_toggle_min_size_75():
    _app()
    toggle = ConsoleToggle("X", "coupler", 0)
    toggle.set_scale(10, 10)
    assert toggle.width() == 75 and toggle.height() == 75
    assert toggle.minimumWidth() == 75


def test_checked_property_updates():
    _app()
    toggle = ConsoleToggle("X", "voice", 0)
    toggle.set_checked(True)
    assert toggle.property("checked") is True and toggle.isChecked()
    assert toggle.property("role") == "voice"
    assert toggle.objectName() == "console-voice"
