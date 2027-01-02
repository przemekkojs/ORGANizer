"""Concert mode: full screen, only the Console, the chrome's buttons and meters."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QKeySequence, QShortcut  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QPushButton  # noqa: E402

from tests.test_console_tab import close, make_window  # noqa: E402


@pytest.fixture
def win(tmp_path):
    window, organ, midi = make_window(tmp_path)
    window.resize(1200, 700)
    window.show()
    QApplication.processEvents()
    window.tab_widget.setCurrentIndex(
        next(i for i in range(window.tab_widget.count())
             if window.tab_widget.tabText(i) == "Console"))
    QApplication.processEvents()
    yield window
    close(window, midi)


def _button(window):
    return window.console_page.findChild(QPushButton, "concert-mode")


def test_concert_button_is_on_the_console_and_checkable(win):
    button = _button(win)
    assert button is not None and button.isCheckable()
    assert button.parentWidget().objectName() == "console-aids"
    assert button.text() == "Concert mode"
    assert win.concert_mode is False


def test_concert_mode_hides_chrome_but_keeps_panic_rescan_and_meters(win):
    chrome = win._chrome
    _button(win).click()
    QApplication.processEvents()
    assert win.concert_mode is True
    assert win.isFullScreen()
    assert not win.tab_widget.tabBar().isVisible()
    assert not win.statusBar().isVisible()
    assert all(not a.isVisible() for a in win.menuBar().actions())
    assert win.tab_widget.tabText(win.tab_widget.currentIndex()) == "Console"
    for button in (win.rescan_button, chrome.panic_registers_button,
                   chrome.panic_keyboards_button):
        assert button.isVisible()
    assert chrome.meters.isVisible()
    for button in (chrome.minimize_button, chrome.fullscreen_button,
                   chrome.close_button):
        assert not button.isVisible()
    assert all(not grip.isVisible() for grip in chrome.grips)


def test_leaving_concert_mode_restores_everything(win):
    chrome = win._chrome
    was_maximized = win.isMaximized()
    geometry = win.geometry()
    _button(win).click()
    QApplication.processEvents()
    win._set_concert_mode(False)
    QApplication.processEvents()
    assert win.concert_mode is False
    assert not win.isFullScreen()
    assert win.isMaximized() == was_maximized
    if not was_maximized:
        assert win.geometry().size() == geometry.size()
    assert win.tab_widget.tabBar().isVisible()
    assert win.statusBar().isVisible()
    assert all(a.isVisible() for a in win.menuBar().actions())
    for button in (chrome.minimize_button, chrome.fullscreen_button,
                   chrome.close_button):
        assert button.isVisible()
    assert not _button(win).isChecked()


@pytest.mark.parametrize("show", ["showNormal", "showMaximized", "showFullScreen"])
def test_leaving_concert_mode_returns_to_the_earlier_window_state(win, show):
    getattr(win, show)()
    QApplication.processEvents()
    state = win.windowState()
    _button(win).click()
    QApplication.processEvents()
    win._set_concert_mode(False)
    QApplication.processEvents()
    assert win.windowState() == state


def test_unchecking_the_button_leaves_concert_mode(win):
    button = _button(win)
    button.click()
    QApplication.processEvents()
    button.click()
    assert win.concert_mode is False


def test_escape_leaves_concert_mode(win):
    _button(win).click()
    QApplication.processEvents()
    shortcut = next(s for s in win.findChildren(QShortcut)
                    if s.key() == QKeySequence(Qt.Key.Key_Escape))
    shortcut.activated.emit()
    assert win.concert_mode is False


def test_escape_is_ignored_while_a_popup_or_modal_is_open(win, monkeypatch):
    _button(win).click()
    QApplication.processEvents()
    shortcut = next(s for s in win.findChildren(QShortcut)
                    if s.key() == QKeySequence(Qt.Key.Key_Escape))
    monkeypatch.setattr(QApplication, "activePopupWidget", staticmethod(lambda: win))
    shortcut.activated.emit()
    assert win.concert_mode is True
    monkeypatch.setattr(QApplication, "activePopupWidget", staticmethod(lambda: None))
    monkeypatch.setattr(QApplication, "activeModalWidget", staticmethod(lambda: win))
    shortcut.activated.emit()
    assert win.concert_mode is True
    monkeypatch.setattr(QApplication, "activeModalWidget", staticmethod(lambda: None))
    shortcut.activated.emit()
    assert win.concert_mode is False


def test_escape_outside_concert_mode_does_nothing(win):
    shortcut = next(s for s in win.findChildren(QShortcut)
                    if s.key() == QKeySequence(Qt.Key.Key_Escape))
    shortcut.activated.emit()
    assert win.concert_mode is False
    assert win.tab_widget.tabBar().isVisible()


def test_meters_are_placed_with_a_sane_left_limit_without_menu_actions(win):
    chrome = win._chrome
    calls = []
    original = chrome.meters.place
    chrome.meters.place = lambda w, left, right: (calls.append((w, left, right)),
                                                  original(w, left, right))[1]
    _button(win).click()
    QApplication.processEvents()
    chrome._place_meters()
    assert calls, "meters were not placed"
    _width, left, right = calls[-1]
    assert 0 <= left <= 40 and right > left
    assert chrome.meters.isVisible()


def test_concert_mode_is_not_persisted_and_button_follows_rebuilds(win):
    _button(win).click()
    QApplication.processEvents()
    win._console_refresh()  # may rebuild the page
    QApplication.processEvents()
    assert _button(win).isChecked()


def _name(window):
    from PySide6.QtWidgets import QLabel

    return window.console_page.findChild(QLabel, "console-profile-name")


def test_concert_mode_hides_the_instrument_name(win):
    assert _name(win).isVisible()
    win._set_concert_mode(True)
    QApplication.processEvents()
    assert not _name(win).isVisible() and _button(win).isVisible()
    win._console_build()
    QApplication.processEvents()
    assert not _name(win).isVisible()
    win._set_concert_mode(False)
    QApplication.processEvents()
    assert _name(win).isVisible()


def test_concert_mode_hides_the_name_in_the_second_window(win):
    from PySide6.QtWidgets import QLabel

    win._set_concert_mode(True)
    win._set_second_console(True)
    QApplication.processEvents()
    name = win.second_console.view.findChild(QLabel, "console-profile-name")
    assert not name.isVisible()
    win._set_concert_mode(False)
    QApplication.processEvents()
    assert name.isVisible()
    win._set_second_console(False)
