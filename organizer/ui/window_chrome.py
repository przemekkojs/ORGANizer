"""Frameless main window: custom minimize / full screen / close buttons.

``WindowChrome`` removes the native title bar and puts three buttons in the
top-right corner of the menu bar. Dragging an empty part of the menu bar moves
the window (double-click toggles maximize), and the window edges resize it,
both through the platform's native move/resize so behaviour stays natural.
Edges are handled by transparent grip widgets, so the chrome filters only the
window and the menu bar (no app-wide event filter on every widget's events).
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import (
    QHBoxLayout,
    QMainWindow,
    QToolButton,
    QToolTip,
    QWidget,
)

from organizer.ui.meters import ResourceMeters
from organizer.ui.theming.manager import current_theme_manager

METER_MARGIN = 12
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


_GRIP_EDGES = (
    Qt.Edge.LeftEdge,
    Qt.Edge.RightEdge,
    Qt.Edge.TopEdge,
    Qt.Edge.BottomEdge,
    Qt.Edge.LeftEdge | Qt.Edge.TopEdge,
    Qt.Edge.RightEdge | Qt.Edge.TopEdge,
    Qt.Edge.LeftEdge | Qt.Edge.BottomEdge,
    Qt.Edge.RightEdge | Qt.Edge.BottomEdge,
)

# Window events after which the grips are re-placed and raised above content.
_GRIP_EVENTS = frozenset(
    (
        QEvent.Type.Resize,
        QEvent.Type.Show,
        QEvent.Type.WindowStateChange,
        QEvent.Type.ChildAdded,
    )
)


class _ResizeGrip(QWidget):
    """Invisible strip (or corner square) along one window edge.

    It paints nothing and carries a static resize cursor; a left press starts
    the platform's native resize for its edge(s).
    """

    def __init__(self, window: QMainWindow, edges: Qt.Edge) -> None:
        super().__init__(window)
        self.edges = edges
        self.setObjectName("window-resize-grip")
        self.setCursor(_CURSORS[edges])
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)

    def rect_for(self, width: int, height: int, band: int) -> QRect:
        edges = self.edges
        horizontal = edges & (Qt.Edge.LeftEdge | Qt.Edge.RightEdge)
        vertical = edges & (Qt.Edge.TopEdge | Qt.Edge.BottomEdge)
        if horizontal:
            x, w = (0 if edges & Qt.Edge.LeftEdge else width - band), band
        else:
            x, w = band, max(0, width - 2 * band)
        if vertical:
            y, h = (0 if edges & Qt.Edge.TopEdge else height - band), band
        else:
            y, h = band, max(0, height - 2 * band)
        return QRect(x, y, w, h)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            handle = self.window().windowHandle()
            if handle is not None:
                handle.startSystemResize(self.edges)
                event.accept()
                return
        event.ignore()


def window_minimized(window: QMainWindow) -> bool:
    return bool(window.windowState() & Qt.WindowState.WindowMinimized)


class WindowChrome(QObject):
    def __init__(self, window: QMainWindow, sound_service=None,
                 on_panic_registers=None, on_panic_keyboards=None,
                 on_rescan=None) -> None:
        super().__init__(window)
        self._window = window
        self._alive = True
        self._concert = False
        window.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)

        self.container = QWidget(window)
        self.container.setObjectName("window-chrome")
        layout = QHBoxLayout(self.container)
        layout.setContentsMargins(0, 0, 4, 0)
        layout.setSpacing(0)
        self.minimize_button = self._button("Minimize", "chrome", lambda: self._window.showMinimized())
        self.fullscreen_button = self._button("Full screen", "chrome", self.toggle_fullscreen)
        self.close_button = self._button("Close", "chrome-close", lambda: self._window.close())
        self.panic_registers_button = self._panic_button(
            "Panic R", "Panic Registers: all registers off",
            "panic-registers", on_panic_registers)
        self.panic_keyboards_button = self._panic_button(
            "Panic K", "Panic Keyboards: release all notes",
            "panic-keyboards", on_panic_keyboards)
        self.rescan_button = self._text_button(
            "Rescan MIDI", "Rescan the MIDI devices", "rescan-midi", "rescan",
            on_rescan)
        for button in (self.rescan_button, self.panic_registers_button,
                       self.panic_keyboards_button,
                       self.minimize_button, self.fullscreen_button, self.close_button):
            layout.addWidget(button)
        window.menuBar().setCornerWidget(self.container, Qt.Corner.TopRightCorner)
        self.container.show()

        # Transparent edge/corner grips on top of the content: Qt shows their
        # cursor natively and only a press on one reaches Python, so no
        # app-wide event filter is needed for resizing.
        self.grips = [_ResizeGrip(window, edges) for edges in _GRIP_EDGES]

        self._menubar = window.menuBar()
        self.meters = (ResourceMeters(sound_service, parent=self._menubar)
                       if sound_service is not None else None)
        self._menubar.installEventFilter(self)
        window.installEventFilter(self)
        window.destroyed.connect(self._detach)
        self._layout_grips()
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

    def _panic_button(self, text: str, tooltip: str, name: str, handler) -> QToolButton:
        return self._text_button(text, tooltip, name, "panic", handler)

    def _text_button(self, text: str, tooltip: str, name: str, role: str,
                     handler) -> QToolButton:
        button = QToolButton(self.container)
        button.setObjectName(name)
        button.setProperty("role", role)
        button.setText(text)
        button.setToolTip(tooltip)
        button.setAccessibleName(tooltip)
        button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        button.setCursor(Qt.CursorShape.ArrowCursor)
        button.clicked.connect(lambda _checked=False: handler() if handler else None)
        return button

    def set_concert(self, enabled: bool) -> None:
        """Concert mode: only Panic, Rescan and the meters stay; no window
        buttons and no resize grips."""
        self._concert = enabled
        for button in (self.minimize_button, self.fullscreen_button,
                       self.close_button):
            button.setVisible(not enabled)
        self._layout_grips()
        self._place_meters()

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

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        # Installed on the window and the menu bar only (never app-wide), so
        # events of the many child widgets never reach Python here.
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
            if kind in _GRIP_EVENTS:
                self._layout_grips()
            if kind == QEvent.Type.WindowStateChange:
                self._refresh()
                if self.meters is not None:
                    self.meters.set_sampling(not window_minimized(self._window))
            return False
        if watched is self._menubar:
            return self._menubar_event(event)
        return False

    def _layout_grips(self) -> None:
        window = self._window
        visible = not (window.isFullScreen() or window.isMaximized()
                       or self._concert)
        width, height = window.width(), window.height()
        band = EDGE_BAND
        for grip in self.grips:
            if not visible:
                grip.hide()
                continue
            grip.setGeometry(grip.rect_for(width, height, band))
            grip.show()
            grip.raise_()

    def _place_meters_if_alive(self) -> None:
        if self._alive:
            try:
                self._place_meters()
            except RuntimeError:
                self._detach()

    def _place_meters(self) -> None:
        if self.meters is None:
            return
        bar = self._menubar
        actions = [action for action in bar.actions() if action.isVisible()]
        left = (bar.actionGeometry(actions[-1]).right() + METER_MARGIN
                if actions else METER_MARGIN)
        right = self.container.geometry().left() - METER_MARGIN
        self.meters.place(bar.width(), left, right)

    def _menubar_event(self, event: QEvent) -> bool:
        kind = event.type()
        if kind == QEvent.Type.Resize:
            QTimer.singleShot(0, self._place_meters_if_alive)
            return False
        if kind == QEvent.Type.LayoutRequest:
            self._place_meters()
            return False
        if kind == QEvent.Type.ToolTip and (
                self.meters is not None and self.meters.isVisible()):
            pos = event.pos()
            if self.meters.geometry().contains(pos):
                text = self.meters.tooltip_at(pos.x() - self.meters.x())
                if text:
                    QToolTip.showText(event.globalPos(), text, self._menubar)
                else:
                    QToolTip.hideText()
                return True
            return False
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
