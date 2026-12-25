"""The second Console window, for another monitor: the console's other half."""

from __future__ import annotations

from PySide6.QtCore import QRect, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget

DEFAULT_SIZE = (1180, 820)
MINIMUM_SIZE = (640, 480)
# How much of the window's top edge must be on a monitor to drag it from there.
GRAB_WIDTH = 100
GRAB_HEIGHT = 30


def visible_geometry(saved: list[int], screens: list[QRect]) -> QRect:
    """``saved`` (x, y, width, height), or centred on the primary (first) screen
    when its top edge is on no monitor."""
    rect = QRect(*saved)
    top = QRect(rect.x(), rect.y(), rect.width(), GRAB_HEIGHT)
    for screen in screens:
        shown = screen.intersected(top)
        if shown.width() >= GRAB_WIDTH and shown.height() >= GRAB_HEIGHT // 2:
            return rect
    primary = screens[0]
    moved = QRect(0, 0, min(rect.width(), primary.width()),
                  min(rect.height(), primary.height()))
    moved.moveCenter(primary.center())
    return moved


class ConsoleWindow(QWidget):
    """A plain framed top-level window around a ``ConsoleView``."""

    closed = Signal()

    def __init__(self, view: QWidget) -> None:
        super().__init__(None, Qt.WindowType.Window)
        self.setObjectName("second-console")
        self.setWindowTitle("ORGANizer \u2014 Console 2")
        self.setMinimumSize(*MINIMUM_SIZE)
        self.resize(*DEFAULT_SIZE)
        self.view = view
        self._was_maximized = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.addWidget(view)
        QShortcut(QKeySequence(Qt.Key.Key_F11), self).activated.connect(
            self.toggle_fullscreen)
        QShortcut(QKeySequence(Qt.Key.Key_Escape), self).activated.connect(
            self._escape_pressed)

    def toggle_fullscreen(self) -> None:
        if self.isFullScreen():
            self.leave_fullscreen()
        else:
            self._was_maximized = self.isMaximized()
            self.showFullScreen()

    def leave_fullscreen(self) -> None:
        if not self.isFullScreen():
            return
        if self._was_maximized:
            self.showMaximized()
        else:
            self.showNormal()

    def _escape_pressed(self) -> None:
        if (QApplication.activePopupWidget() is None
                and QApplication.activeModalWidget() is None):
            self.leave_fullscreen()

    def state(self) -> dict:
        """What is remembered between runs."""
        rect = self.normalGeometry()
        if not rect.isValid():
            rect = self.geometry()
        return {
            "geometry": [rect.x(), rect.y(), rect.width(), rect.height()],
            "maximized": self.isMaximized() or (
                self.isFullScreen() and self._was_maximized),
            "fullscreen": self.isFullScreen(),
        }

    def show_as(self, state: dict) -> None:
        """Show where and how it was last."""
        saved = state.get("geometry")
        screens = [s.availableGeometry() for s in QApplication.screens()]
        primary = QApplication.primaryScreen()
        if primary is not None:
            screens.insert(0, primary.availableGeometry())
        if saved and screens:
            self.setGeometry(visible_geometry(saved, screens))
        self._was_maximized = bool(state.get("maximized"))
        if state.get("fullscreen"):
            self.showFullScreen()
        elif self._was_maximized:
            self.showMaximized()
        else:
            self.show()

    def closeEvent(self, event) -> None:  # noqa: N802 (Qt API)
        super().closeEvent(event)
        self.closed.emit()
