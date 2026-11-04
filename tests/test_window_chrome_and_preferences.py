"""Frameless window chrome, Preferences dialog and tab background colors."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QPoint, QSize, Qt  # noqa: E402
from PySide6.QtGui import QPalette  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QMainWindow  # noqa: E402

from organizer.services.midi_service import MidiService  # noqa: E402
from organizer.services.organ_service import OrganService  # noqa: E402
from organizer.ui.dialogs.preferences_dialog import PreferencesDialog  # noqa: E402
from organizer.ui.main_window import MainWindow  # noqa: E402
from organizer.ui.theming.bootstrap import install_theme  # noqa: E402
from organizer.ui.theming.settings import UiSettings  # noqa: E402
from organizer.ui.window_chrome import WindowChrome, resize_edges  # noqa: E402
from tests.fakes import FakeRtMidi  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def themed(app, tmp_path):
    settings = UiSettings(tmp_path / "ui.json")
    manager = install_theme(app, settings)
    yield manager, settings
    app.setStyleSheet("")


# ---- palette / backgrounds ------------------------------------------------

@pytest.mark.parametrize("name", ["graphite", "light", "midnight"])
def test_application_palette_follows_theme(themed, app, name):
    manager, _ = themed
    manager.set_theme(name)
    palette = app.palette()
    assert palette.color(QPalette.ColorRole.Window).name() == manager.color("background").name()
    assert palette.color(QPalette.ColorRole.Base).name() == manager.color("surface").name()
    assert palette.color(QPalette.ColorRole.WindowText).name() == manager.color("text_primary").name()
    assert palette.color(QPalette.ColorRole.Button).name() == manager.color("surface_elevated").name()


def _make_window(app, tmp_path, settings):
    organ = OrganService(tmp_path / "organizer.json")
    midi = MidiService(
        organ, rtmidi_module=FakeRtMidi(["Device", "ORGANizer-Input", "ORGANizer-Output"])
    )
    organ.create_empty_profile("Chrome")
    window = MainWindow(organ, midi, ui_settings=settings)
    window.resize(1000, 700)
    window.show()
    window._render_all()
    app.processEvents()
    return window, midi


def _close(window, midi):
    window._message_timer.stop()
    window.close()
    midi.shutdown()


@pytest.mark.parametrize("name", ["graphite", "light", "midnight"])
def test_every_tab_uses_theme_background(themed, app, tmp_path, name):
    manager, settings = themed
    manager.set_theme(name)
    window, midi = _make_window(app, tmp_path, settings)
    try:
        allowed = {manager.color(r).name() for r in ("background", "surface", "surface_elevated")}
        for index in range(window.tab_widget.count()):
            window.tab_widget.setCurrentIndex(index)
            app.processEvents()
            image = window.tab_widget.grab().toImage()
            for x, y in (
                (image.width() - 40, image.height() - 60),
                (image.width() // 2, image.height() - 60),
            ):
                assert image.pixelColor(x, y).name() in allowed, (
                    window.tab_widget.tabText(index), image.pixelColor(x, y).name()
                )
    finally:
        _close(window, midi)


# ---- window chrome --------------------------------------------------------

def test_resize_edges_pure_function():
    size = QSize(400, 300)
    assert resize_edges(QPoint(200, 150), size) == Qt.Edge(0)
    assert resize_edges(QPoint(2, 150), size) == Qt.Edge.LeftEdge
    assert resize_edges(QPoint(398, 150), size) == Qt.Edge.RightEdge
    assert resize_edges(QPoint(200, 1), size) == Qt.Edge.TopEdge
    assert resize_edges(QPoint(200, 298), size) == Qt.Edge.BottomEdge
    assert resize_edges(QPoint(1, 1), size) == Qt.Edge.LeftEdge | Qt.Edge.TopEdge
    assert resize_edges(QPoint(399, 299), size) == Qt.Edge.RightEdge | Qt.Edge.BottomEdge


def test_chrome_makes_window_frameless_with_corner_buttons(themed, app):
    window = QMainWindow()
    window.menuBar().addMenu("File")
    chrome = WindowChrome(window)
    assert window.windowFlags() & Qt.WindowType.FramelessWindowHint
    corner = window.menuBar().cornerWidget(Qt.Corner.TopRightCorner)
    assert corner is chrome.container
    for button in (chrome.minimize_button, chrome.fullscreen_button, chrome.close_button):
        assert button.parent() is chrome.container
        assert not button.icon().isNull()
        assert button.accessibleName()
    assert chrome.close_button.property("role") == "chrome-close"
    window.close()


def test_chrome_buttons_act_on_window(themed, app, monkeypatch):
    window = QMainWindow()
    window.menuBar().addMenu("File")
    window.resize(600, 400)
    chrome = WindowChrome(window)
    window.show()
    app.processEvents()

    minimized = []
    monkeypatch.setattr(window, "showMinimized", lambda: minimized.append(True))
    chrome.minimize_button.click()
    assert minimized == [True]

    chrome.fullscreen_button.click()
    app.processEvents()
    assert window.isFullScreen()
    assert chrome.fullscreen_button.toolTip() == "Exit full screen"
    chrome.fullscreen_button.click()
    app.processEvents()
    assert not window.isFullScreen()
    assert chrome.fullscreen_button.toolTip() == "Full screen"

    chrome.close_button.click()
    assert not window.isVisible()


def test_chrome_icons_follow_theme(themed, app):
    manager, _ = themed
    window = QMainWindow()
    window.menuBar().addMenu("File")
    chrome = WindowChrome(window)
    before = chrome.close_button.icon().pixmap(16, 16).toImage()
    manager.set_theme("light")
    after = chrome.close_button.icon().pixmap(16, 16).toImage()
    assert before != after
    window.close()


def test_main_window_is_frameless_and_has_settings_menu(themed, app, tmp_path):
    _, settings = themed
    window, midi = _make_window(app, tmp_path, settings)
    try:
        assert window.windowFlags() & Qt.WindowType.FramelessWindowHint
        titles = [action.text().replace("&", "") for action in window.menuBar().actions()]
        assert titles == ["File", "MIDI", "Settings"]
        menu = window.menuBar().actions()[2].menu()
        assert [a.text() for a in menu.actions()] == ["Preferences..."]
        assert window._chrome.close_button.isVisible()
    finally:
        _close(window, midi)


# ---- preferences ----------------------------------------------------------

def test_preferences_lists_themes_and_selects_current(themed, app):
    manager, settings = themed
    manager.set_theme("light")
    dialog = PreferencesDialog(manager, settings)
    names = [dialog.theme_combo.itemData(i) for i in range(dialog.theme_combo.count())]
    assert {"graphite", "light", "midnight"} <= set(names)
    assert dialog.theme_combo.currentData() == "light"
    assert dialog.theme_combo.itemText(names.index("graphite")) == "Graphite"


def test_preferences_previews_live_and_saves_on_ok(themed, app):
    manager, settings = themed
    dialog = PreferencesDialog(manager, settings)
    dialog.theme_combo.setCurrentIndex(dialog.theme_combo.findData("midnight"))
    assert manager.theme_name == "midnight"  # live preview
    assert UiSettings(settings.path).theme == "graphite"  # not saved yet
    dialog.ok_button.click()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert manager.theme_name == "midnight"
    assert UiSettings(settings.path).theme == "midnight"


def test_preferences_cancel_reverts_preview(themed, app):
    manager, settings = themed
    dialog = PreferencesDialog(manager, settings)
    dialog.theme_combo.setCurrentIndex(dialog.theme_combo.findData("light"))
    assert manager.theme_name == "light"
    dialog.cancel_button.click()
    assert dialog.result() == QDialog.DialogCode.Rejected
    assert manager.theme_name == "graphite"
    assert UiSettings(settings.path).theme == "graphite"


def test_preferences_close_button_also_reverts(themed, app):
    manager, settings = themed
    dialog = PreferencesDialog(manager, settings)
    dialog.theme_combo.setCurrentIndex(dialog.theme_combo.findData("light"))
    dialog.close_button.click()
    assert manager.theme_name == "graphite"


def test_preferences_opens_from_menu(themed, app, tmp_path, monkeypatch):
    _, settings = themed
    window, midi = _make_window(app, tmp_path, settings)
    try:
        opened = []
        monkeypatch.setattr(
            PreferencesDialog, "exec", lambda self: opened.append(self) or 0
        )
        menu = window.menuBar().actions()[2].menu()
        menu.actions()[0].trigger()
        assert len(opened) == 1
    finally:
        _close(window, midi)
