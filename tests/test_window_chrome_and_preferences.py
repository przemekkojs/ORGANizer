"""Frameless window chrome, Preferences dialog and tab background colors."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QEvent, QPoint, QPointF, QSize, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent, QPalette, QWindow  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication,
    QDialog,
    QLabel,
    QMainWindow,
    QVBoxLayout,
    QWidget,
)

from organizer.services.midi_service import MidiService  # noqa: E402
from organizer.services.organ_service import OrganService  # noqa: E402
from organizer.ui.dialogs.preferences_dialog import PreferencesDialog  # noqa: E402
from organizer.ui.main_window import MainWindow  # noqa: E402
from organizer.ui.theming.bootstrap import install_theme  # noqa: E402
from organizer.ui.theming.settings import UiSettings  # noqa: E402
from organizer.ui.window_chrome import WindowChrome, resize_edges  # noqa: E402
from tests.fakes import FakeRtMidi  # noqa: E402
from tests.qt_support import dispose_window  # noqa: E402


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
    dispose_window(window, midi)


@pytest.mark.parametrize("name", ["graphite", "light", "midnight"])
def test_every_tab_uses_theme_background(themed, app, tmp_path, name):
    manager, settings = themed
    manager.set_theme(name)
    window, midi = _make_window(app, tmp_path, settings)
    try:
        allowed = {manager.color(r).name() for r in ("background", "surface", "surface_elevated")}
        for index in range(window.tab_widget.count()):
            if window.tab_widget.tabText(index) == "Crescendo":
                continue  # the matrix fills the tab; its scroll bars are drawn there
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


def _mouse(kind, pos, button=Qt.MouseButton.LeftButton, widget=None):
    local = QPointF(pos)
    global_pos = QPointF(widget.mapToGlobal(pos)) if widget is not None else local
    buttons = button if kind != QEvent.Type.MouseMove else Qt.MouseButton.NoButton
    return QMouseEvent(kind, local, global_pos, button, buttons, Qt.KeyboardModifier.NoModifier)


def _chrome_window(app, size=(600, 400)):
    window = QMainWindow()
    window.menuBar().addMenu("File")
    central = QWidget()
    layout = QVBoxLayout(central)
    inner = QWidget()
    inner_layout = QVBoxLayout(inner)
    label = QLabel("deep child")
    inner_layout.addWidget(label)
    layout.addWidget(inner)
    window.setCentralWidget(central)
    window.resize(*size)
    chrome = WindowChrome(window)
    window.show()
    app.processEvents()
    return window, chrome, label


def _dispose(app, window):
    window.close()
    window.deleteLater()
    # Only this window: a global flush also deletes other tests' leftovers.
    app.sendPostedEvents(window, QEvent.Type.DeferredDelete)
    app.processEvents()


def test_chrome_filter_not_called_for_child_events(themed, app, monkeypatch):
    seen = []
    original = WindowChrome.eventFilter

    def spy(self, watched, event):
        seen.append(watched)
        return original(self, watched, event)

    monkeypatch.setattr(WindowChrome, "eventFilter", spy)
    window, chrome, label = _chrome_window(app)
    try:
        seen.clear()
        for i in range(1000):
            app.sendEvent(label, _mouse(QEvent.Type.MouseMove, QPoint(5 + i % 20, 5)))
        label.setText("changed")
        label.update()
        app.processEvents()
        assert not any(watched is label for watched in seen)
        # only the window (ignored child mouse events propagate up to it) and
        # the menu bar; never the child itself, as an app-wide filter would
        assert all(watched is window or watched is window.menuBar() for watched in seen)
    finally:
        _dispose(app, window)


def test_menubar_press_on_empty_area_starts_system_move(themed, app, monkeypatch):
    window, chrome, _ = _chrome_window(app)
    try:
        moves = []
        monkeypatch.setattr(QWindow, "startSystemMove", lambda self: moves.append(True) or True)
        menubar = window.menuBar()
        empty = QPoint(menubar.width() // 2, menubar.height() // 2)
        assert menubar.actionAt(empty) is None
        app.sendEvent(menubar, _mouse(QEvent.Type.MouseButtonPress, empty, widget=menubar))
        assert moves == [True]
        # pressing a menu title opens the menu instead of moving
        title = menubar.actionGeometry(menubar.actions()[0]).center()
        app.sendEvent(menubar, _mouse(QEvent.Type.MouseButtonPress, title, widget=menubar))
        assert moves == [True]
        if menubar.activeAction() is not None and menubar.activeAction().menu():
            menubar.activeAction().menu().close()
    finally:
        _dispose(app, window)


def test_menubar_double_click_toggles_maximize(themed, app, monkeypatch):
    window, chrome, _ = _chrome_window(app)
    try:
        toggled = []
        monkeypatch.setattr(chrome, "toggle_maximized", lambda: toggled.append(True))
        menubar = window.menuBar()
        empty = QPoint(menubar.width() // 2, menubar.height() // 2)
        app.sendEvent(menubar, _mouse(QEvent.Type.MouseButtonDblClick, empty, widget=menubar))
        assert toggled == [True]
    finally:
        _dispose(app, window)


def test_edge_grips_show_resize_cursors_and_start_system_resize(themed, app, monkeypatch):
    window, chrome, _ = _chrome_window(app, size=(600, 400))
    try:
        resizes = []
        monkeypatch.setattr(
            QWindow, "startSystemResize", lambda self, edges: resizes.append(edges) or True
        )
        expected = {
            QPoint(300, 1): (Qt.Edge.TopEdge, Qt.CursorShape.SizeVerCursor),
            QPoint(300, 398): (Qt.Edge.BottomEdge, Qt.CursorShape.SizeVerCursor),
            QPoint(1, 200): (Qt.Edge.LeftEdge, Qt.CursorShape.SizeHorCursor),
            QPoint(598, 200): (Qt.Edge.RightEdge, Qt.CursorShape.SizeHorCursor),
            QPoint(1, 1): (Qt.Edge.LeftEdge | Qt.Edge.TopEdge, Qt.CursorShape.SizeFDiagCursor),
            QPoint(598, 398): (
                Qt.Edge.RightEdge | Qt.Edge.BottomEdge, Qt.CursorShape.SizeFDiagCursor,
            ),
            QPoint(598, 1): (Qt.Edge.RightEdge | Qt.Edge.TopEdge, Qt.CursorShape.SizeBDiagCursor),
            QPoint(1, 398): (
                Qt.Edge.LeftEdge | Qt.Edge.BottomEdge, Qt.CursorShape.SizeBDiagCursor,
            ),
        }
        for point, (edges, cursor) in expected.items():
            grip = window.childAt(point)
            assert grip is not None and grip.cursor().shape() == cursor, point
            resizes.clear()
            local = grip.mapFrom(window, point)
            app.sendEvent(grip, _mouse(QEvent.Type.MouseButtonPress, local, widget=grip))
            assert resizes == [edges], point
        # the interior is the ordinary content, not a grip
        interior = window.childAt(QPoint(300, 200))
        assert interior is not None and interior.cursor().shape() == Qt.CursorShape.ArrowCursor
    finally:
        _dispose(app, window)


def test_edge_grips_follow_resize_and_hide_when_maximized(themed, app):
    window, chrome, _ = _chrome_window(app, size=(600, 400))
    try:
        window.resize(700, 500)
        app.processEvents()
        assert window.childAt(QPoint(698, 250)).cursor().shape() == Qt.CursorShape.SizeHorCursor
        window.showFullScreen()
        app.processEvents()
        assert all(not grip.isVisible() for grip in chrome.grips)
        window.showNormal()
        app.processEvents()
        assert all(grip.isVisible() for grip in chrome.grips)
    finally:
        _dispose(app, window)


def test_main_window_is_frameless_and_has_settings_menu(themed, app, tmp_path):
    _, settings = themed
    window, midi = _make_window(app, tmp_path, settings)
    try:
        assert window.windowFlags() & Qt.WindowType.FramelessWindowHint
        titles = [action.text().replace("&", "") for action in window.menuBar().actions()]
        assert titles == ["File", "MIDI", "Settings", "View"]
        menu = window.menuBar().actions()[2].menu()
        assert [a.text() for a in menu.actions()] == ["Preferences...", "Sample library..."]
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


def _last_menu_right(window):
    bar = window.menuBar()
    return bar.actionGeometry(bar.actions()[-1]).right()


def test_main_window_has_meters_in_menu_bar_and_they_do_not_overlap_menus(themed, app, tmp_path):
    _, settings = themed
    window, midi = _make_window(app, tmp_path, settings)
    try:
        window.resize(1280, 700)  # offscreen fonts make the menus wide
        app.processEvents()
        meters = window._chrome.meters
        assert meters.parent() is window.menuBar()
        assert meters.isVisible()
        assert meters.geometry().left() > _last_menu_right(window)
        assert meters.geometry().right() < window._chrome.container.geometry().left()
    finally:
        _close(window, midi)


def test_sampling_pauses_when_minimised_and_resumes_on_restore(themed, app, tmp_path):
    _, settings = themed
    window, midi = _make_window(app, tmp_path, settings)
    try:
        window.show()
        app.processEvents()
        meters = window._chrome.meters
        assert meters._timer.isActive()
        window.setWindowState(Qt.WindowState.WindowMinimized)
        app.sendEvent(window, QEvent(QEvent.Type.WindowStateChange))
        assert not meters._timer.isActive()
        window.setWindowState(Qt.WindowState.WindowNoState)
        app.sendEvent(window, QEvent(QEvent.Type.WindowStateChange))
        assert meters._timer.isActive()
    finally:
        _close(window, midi)


def test_meters_hidden_at_minimum_width_without_overlap(themed, app, tmp_path):
    _, settings = themed
    window, midi = _make_window(app, tmp_path, settings)
    try:
        window.resize(780, 700)
        app.processEvents()
        meters = window._chrome.meters
        if meters.isVisible():
            assert meters.geometry().left() > _last_menu_right(window)
            assert meters.geometry().right() < window._chrome.container.geometry().left()
    finally:
        _close(window, midi)


def test_meter_tooltips_per_bar_and_filter(themed, app, tmp_path):
    from PySide6.QtGui import QHelpEvent
    from PySide6.QtWidgets import QToolTip
    _, settings = themed
    window, midi = _make_window(app, tmp_path, settings)
    try:
        window.resize(1280, 700)  # offscreen fonts make the menus wide
        app.processEvents()
        chrome = window._chrome
        meters = chrome.meters
        w = meters.bar_width
        assert meters.tooltip_at(w // 2).startswith("RAM")
        assert meters.tooltip_at(w + 10 + w // 2).startswith("CPU")
        assert meters.tooltip_at(2 * (w + 10) + 1).startswith("Polyphony")
        assert meters.tooltip_at(3 * (w + 10) + 1).startswith("Level")
        assert meters.tooltip_at(w + 2) is None
        assert meters.tooltip_at(-1) is None
        bar = window.menuBar()
        x = meters.x() + w // 2
        y = meters.y() + 2
        ev = QHelpEvent(QEvent.Type.ToolTip, QPoint(x, y), bar.mapToGlobal(QPoint(x, y)))
        assert chrome.eventFilter(bar, ev) is True
        assert QToolTip.text().startswith("RAM")
        QToolTip.hideText()
        ev2 = QHelpEvent(QEvent.Type.ToolTip, QPoint(2, 2), bar.mapToGlobal(QPoint(2, 2)))
        assert chrome.eventFilter(bar, ev2) is False
    finally:
        _close(window, midi)


def test_theme_change_after_dispose_does_not_raise(themed, app, tmp_path):
    manager, settings = themed
    window, midi = _make_window(app, tmp_path, settings)
    _close(window, midi)
    manager.set_theme("light")
    manager.set_theme("graphite")


@pytest.mark.parametrize("width", [1180, 780])
def test_meter_placement_final_after_resize(themed, app, tmp_path, width):
    _, settings = themed
    window, midi = _make_window(app, tmp_path, settings)
    try:
        window.resize(width, 700)
        app.processEvents()
        app.processEvents()
        meters = window._chrome.meters
        if meters.isVisible():
            assert meters.geometry().left() > _last_menu_right(window)
            assert meters.geometry().right() < window._chrome.container.geometry().left()
    finally:
        _close(window, midi)


# ---- register button size -------------------------------------------------

def test_preferences_has_register_button_size_combo(themed, app):
    from organizer.ui.console_sizes import ButtonSize

    manager, settings = themed
    settings.save_register_button_size(ButtonSize.LARGE)
    dialog = PreferencesDialog(manager, settings)
    combo = dialog.size_combo
    assert combo.objectName() == "preferences-button-size"
    assert [combo.itemText(i) for i in range(combo.count())] == [
        "Compact", "Medium", "Large",
    ]
    assert combo.currentData() == ButtonSize.LARGE


def test_preferences_saves_size_on_ok_only(themed, app):
    from organizer.ui.console_sizes import ButtonSize

    manager, settings = themed
    dialog = PreferencesDialog(manager, settings)
    dialog.size_combo.setCurrentIndex(dialog.size_combo.findData(ButtonSize.COMPACT))
    assert UiSettings(settings.path).register_button_size is ButtonSize.MEDIUM
    dialog.cancel_button.click()
    assert UiSettings(settings.path).register_button_size is ButtonSize.MEDIUM

    dialog = PreferencesDialog(manager, settings)
    dialog.size_combo.setCurrentIndex(dialog.size_combo.findData(ButtonSize.COMPACT))
    dialog.ok_button.click()
    assert UiSettings(settings.path).register_button_size is ButtonSize.COMPACT


def test_changed_size_rebuilds_console_after_preferences(
    themed, app, tmp_path, monkeypatch
):
    from organizer.ui.console_sizes import ButtonSize

    _, settings = themed
    window, midi = _make_window(app, tmp_path, settings)
    try:
        applied = []
        window._apply_register_button_size = lambda: applied.append(True)

        def fake_exec(self):
            self.size_combo.setCurrentIndex(
                self.size_combo.findData(ButtonSize.LARGE)
            )
            self.ok_button.click()
            return 1

        monkeypatch.setattr(PreferencesDialog, "exec", fake_exec)
        window._open_preferences()
        assert applied == [True]
        assert settings.register_button_size is ButtonSize.LARGE
    finally:
        _close(window, midi)


# ---- Master Controls gone; Rescan beside Panic; centred status bar ---------


def test_master_controls_are_gone(themed, app, tmp_path):
    from PySide6.QtWidgets import QGroupBox, QCheckBox

    _, settings = themed
    window, midi = _make_window(app, tmp_path, settings)
    try:
        assert not hasattr(window, "master_section")
        assert not hasattr(window, "through_button")
        titles = [box.title() for box in window.findChildren(QGroupBox)]
        assert "Master Controls" not in titles
        assert not [c for c in window.findChildren(QCheckBox)
                    if c.text() == "MIDI Through"]
    finally:
        _close(window, midi)


def test_rescan_button_sits_beside_panic_and_follows_the_scan(themed, app, tmp_path):
    _, settings = themed
    window, midi = _make_window(app, tmp_path, settings)
    try:
        chrome = window._chrome
        button = window.rescan_button
        assert button is chrome.rescan_button
        assert button.objectName() == "rescan-midi"
        assert button.property("role") == "rescan"
        assert button.parentWidget() is chrome.container
        names = [chrome.container.layout().itemAt(i).widget().objectName()
                 for i in range(chrome.container.layout().count())]
        assert names.index("rescan-midi") < names.index("panic-registers")
        window._scan_state_changed(False, "manual")  # a startup scan may be running
        calls = []
        window.midi_service.rescan = lambda *a, **k: calls.append(1)
        button.click()
        assert calls == [1]
        window._scan_state_changed(True, "manual")
        assert not button.isEnabled()
        window._scan_state_changed(False, "manual")
        assert button.isEnabled()
    finally:
        _close(window, midi)


def test_status_bar_is_centred_and_carries_connection_and_scan_state(
        themed, app, tmp_path):
    from organizer.ui.widgets.centered_status_bar import CenteredStatusBar

    _, settings = themed
    window, midi = _make_window(app, tmp_path, settings)
    try:
        bar = window.statusBar()
        assert isinstance(bar, CenteredStatusBar)
        window._scan_state_changed(True, "manual")
        window.statusBar().clearMessage()
        label = bar.findChild(QLabel, "status-message")
        assert "Manual" in label.text() or "Scanning" in label.text()
        window._scan_state_changed(False, "manual")
        window.statusBar().clearMessage()
        assert "Idle" in label.text()
        assert "connected" in label.text()
        window._application_status_changed("Saved it")
        assert label.text() == "Saved it"
    finally:
        _close(window, midi)
