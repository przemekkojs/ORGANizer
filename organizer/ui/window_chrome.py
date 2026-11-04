"""Frameless main window: custom minimize / full screen / close buttons.

``WindowChrome`` removes the native title bar and puts three buttons in the
top-right corner of the menu bar. Dragging an empty part of the menu bar moves
the window (double-click toggles maximize), and the window edges resize it,
both through the platform's native move/resize so behaviour stays natural.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QPoint, QSize, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QMainWindow,
    QToolButton,
    QWidget,
)

from organizer.ui.theming.manager import current_theme_manager

EDGE_BAND = 6  # px of the window border that starts a resize

_CURSORS = {
    Qt.Edge.LeftEdge: Qt.CursorShape.SizeHorCursor,
    Qt.Edge.RightEdge: Qt.CursorShape.SizeHorCursor,
    Qt.Edge.TopEdge: Qt.CursorShape.SizeVerCursor,
    Qt.Edge.BottomEdge: Qt.CursorShape.SizeVerCursor,
    Qt.Edge.LeftEdge | Qt.Edge.TopEdge: Qt.CursorShape.SizeFDiagCursor,
    Qt.Edge.RightEdge | Qt.Edge.BottomEdge: Qt.CursorShape.SizeFDiagCursor,
    Qt.Edge.RightEdge | Qt.Edge.TopEdge: Qt.CursorShape.SizeBDiagCursor,
    Qt.Edge.LeftEdge | Qt.Edge.BottomEdge: Qt.CursorShape.SizeBDiagCursor,
}


def resize_edges(pos: QPoint, size: QSize, band: int = EDGE_BAND) -> Qt.Edge:
    """Window edges a point (in window coordinates) is within ``band`` px of."""
    edges = Qt.Edge(0)
    if pos.x() < band:
        edges |= Qt.Edge.LeftEdge
    if pos.x() >= size.width() - band:
        edges |= Qt.Edge.RightEdge
    if pos.y() < band:
        edges |= Qt.Edge.TopEdge
    if pos.y() >= size.height() - band:
        edges |= Qt.Edge.BottomEdge
    return edges


class WindowChrome(QObject):
    def __init__(self, window: QMainWindow) -> None:
        super().__init__(window)
        self._window = window
        self._cursor_set = False
        self._alive = True
        window.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)

        self.container = QWidget(window)
        self.container.setObjectName("window-chrome")
        layout = QHBoxLayout(self.container)
        layout.setContentsMargins(0, 0, 4, 0)
        layout.setSpacing(0)
        self.minimize_button = self._button("Minimize", "chrome", lambda: self._window.showMinimized())
        self.fullscreen_button = self._button("Full screen", "chrome", self.toggle_fullscreen)
        self.close_button = self._button("Close", "chrome-close", lambda: self._window.close())
        for button in (self.minimize_button, self.fullscreen_button, self.close_button):
            layout.addWidget(button)
        window.menuBar().setCornerWidget(self.container, Qt.Corner.TopRightCorner)
        self.container.show()

        self._menubar = window.menuBar()
        self._menubar.installEventFilter(self)
        window.installEventFilter(self)
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
        window.destroyed.connect(self._detach)
        current_theme_manager().theme_changed.connect(self._refresh)
        self._refresh()

    # ---- buttons ----------------------------------------------------------
    def _button(self, name: str, role: str, slot) -> QToolButton:
        button = QToolButton(self.container)
        button.setObjectName(f"window-{name.lower().replace(' ', '-')}")
        button.setProperty("role", role)
        button.setAccessibleName(name)
        button.setToolTip(name)
        button.setAutoRaise(True)
        button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        button.setCursor(Qt.CursorShape.ArrowCursor)
        button.clicked.connect(lambda _checked=False: slot())
        return button

    def toggle_fullscreen(self) -> None:
        if self._window.isFullScreen():
            self._window.showNormal()
        else:
            self._window.showFullScreen()
        self._refresh()

    def toggle_maximized(self) -> None:
        if self._window.isFullScreen():
            return
        if self._window.isMaximized():
            self._window.showNormal()
        else:
            self._window.showMaximized()

    def _refresh(self, _name: str = "") -> None:
        manager = current_theme_manager()
        size = QSize(16, 16)
        full = self._window.isFullScreen()
        for button, icon in (
            (self.minimize_button, "action-minimize"),
            (self.fullscreen_button, "action-fullscreen-exit" if full else "action-fullscreen"),
            (self.close_button, "action-close"),
        ):
            button.setIcon(manager.icon(icon, "text_secondary", 16))
            button.setIconSize(size)
        self.fullscreen_button.setToolTip("Exit full screen" if full else "Full screen")
        self.fullscreen_button.setAccessibleName(
            "Exit full screen" if full else "Full screen"
        )

    # ---- move / resize ----------------------------------------------------
    def _detach(self, *_args) -> None:
        self._alive = False
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if not self._alive:
            return False
        try:
            return self._filter(watched, event)
        except RuntimeError:  # window/menu bar already deleted
            self._detach()
            return False

    def _filter(self, watched: QObject, event: QEvent) -> bool:
        kind = event.type()
        if watched is self._window:
            if kind == QEvent.Type.WindowStateChange:
                self._refresh()
            return False
        if watched is self._menubar:
            return self._menubar_event(event)
        if kind in (QEvent.Type.MouseMove, QEvent.Type.MouseButtonPress):
            return self._edge_event(watched, event)
        return False

    def _menubar_event(self, event: QEvent) -> bool:
        kind = event.type()
        if kind not in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
            return False
        if not isinstance(event, QMouseEvent) or event.button() != Qt.MouseButton.LeftButton:
            return False
        if self._menubar.actionAt(event.position().toPoint()) is not None:
            return False
        if kind == QEvent.Type.MouseButtonDblClick:
            self.toggle_maximized()
            return True
        handle = self._window.windowHandle()
        if handle is not None and not self._window.isFullScreen():
            handle.startSystemMove()
            return True
        return False

    def _edge_event(self, watched: QObject, event: QEvent) -> bool:
        window = self._window
        if (
            not isinstance(watched, QWidget)
            or watched.window() is not window
            or window.isFullScreen()
            or window.isMaximized()
            or not isinstance(event, QMouseEvent)
        ):
            self._reset_cursor()
            return False
        local = window.mapFromGlobal(event.globalPosition().toPoint())
        edges = resize_edges(local, window.size())
        if event.type() == QEvent.Type.MouseMove:
            self._set_cursor(edges)
            return False
        if edges and event.button() == Qt.MouseButton.LeftButton:
            handle = window.windowHandle()
            if handle is not None:
                handle.startSystemResize(edges)
                return True
        return False

    def _set_cursor(self, edges: Qt.Edge) -> None:
        shape = _CURSORS.get(edges)
        if shape is None:
            self._reset_cursor()
            return
        if self._cursor_set:
            QApplication.changeOverrideCursor(shape)
        else:
            QApplication.setOverrideCursor(shape)
            self._cursor_set = True

    def _reset_cursor(self) -> None:
        if self._cursor_set:
            QApplication.restoreOverrideCursor()
            self._cursor_set = False
