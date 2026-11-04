"""Frameless, themed dialog base class used by all message/confirm/input dialogs."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from organizer.ui.theming.manager import current_theme_manager

_BUTTON_ICON_ROLE = {
    "confirm": "text_on_accent",
    "destructive": "error",
}


class _TitleBar(QFrame):
    """Custom title bar; dragging it moves the dialog (native system move)."""

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            handle = self.window().windowHandle()
            if handle is not None and handle.startSystemMove():
                event.accept()
                return
        super().mousePressEvent(event)


class BaseDialog(QDialog):
    """Rounded, frameless dialog drawn entirely from the active theme.

    Layout: ``#dialog-surface`` (rounded frame, styled by QSS) containing a
    title bar, a content area (``content_layout``) and a right-aligned button
    row (``add_button``). The top-level window is translucent so the surface's
    rounded corners show through. Esc rejects, Enter presses the default
    button, and the close button is reachable by keyboard.
    """

    def __init__(self, title: str, parent: QWidget | None = None, *, modal: bool = True) -> None:
        super().__init__(parent)
        self.setObjectName("base-dialog")
        self.setWindowTitle(title)
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(modal)
        self.setMinimumWidth(380)
        self._themed_buttons: list[tuple[QPushButton, str, str]] = []
        self._centred = False

        manager = current_theme_manager()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.surface = QFrame(self)
        self.surface.setObjectName("dialog-surface")
        outer.addWidget(self.surface)
        surface_layout = QVBoxLayout(self.surface)
        surface_layout.setContentsMargins(0, 0, 0, 0)
        surface_layout.setSpacing(0)

        self.title_bar = _TitleBar(self.surface)
        self.title_bar.setObjectName("dialog-title-bar")
        self.title_bar.setFixedHeight(int(manager.metric("title_bar_height", 36)))
        bar = QHBoxLayout(self.title_bar)
        bar.setContentsMargins(14, 0, 6, 0)
        self.title_label = QLabel(title, self.title_bar)
        self.title_label.setObjectName("dialog-title")
        self.close_button = QToolButton(self.title_bar)
        self.close_button.setObjectName("dialog-close")
        self.close_button.setAccessibleName("Close")
        self.close_button.setToolTip("Close")
        self.close_button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.close_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_button.clicked.connect(self.reject)
        bar.addWidget(self.title_label, 1)
        bar.addWidget(self.close_button)
        surface_layout.addWidget(self.title_bar)

        body = QWidget(self.surface)
        body.setObjectName("dialog-body")
        body_layout = QVBoxLayout(body)
        margin = int(manager.metric("dialog_margin", 20))
        body_layout.setContentsMargins(margin, margin, margin, margin)
        body_layout.setSpacing(int(manager.metric("spacing", 8)) * 2)
        self.content_layout = QVBoxLayout()
        self.content_layout.setSpacing(int(manager.metric("spacing", 8)))
        body_layout.addLayout(self.content_layout)
        self.button_row = QHBoxLayout()
        self.button_row.setSpacing(int(manager.metric("spacing", 8)))
        self.button_row.addStretch(1)
        body_layout.addLayout(self.button_row)
        surface_layout.addWidget(body)

        manager.theme_changed.connect(self._on_theme_changed)
        self._on_theme_changed()

    # ---- building blocks --------------------------------------------------
    def add_button(
        self,
        text: str,
        role: str = "default",
        icon: str | None = None,
        result: QDialog.DialogCode | None = None,
        default: bool = False,
    ) -> QPushButton:
        """Append a button; ``result`` Accepted/Rejected closes the dialog."""
        button = QPushButton(text, self.surface)
        button.setProperty("role", role)
        button.setAutoDefault(default)
        button.setDefault(default)
        if icon:
            self._themed_buttons.append((button, icon, role))
            self._paint_button_icon(button, icon, role)
        if result == QDialog.DialogCode.Accepted:
            button.clicked.connect(self.accept)
        elif result == QDialog.DialogCode.Rejected:
            button.clicked.connect(self.reject)
        self.button_row.addWidget(button)
        return button

    def _paint_button_icon(self, button: QPushButton, icon: str, role: str) -> None:
        manager = current_theme_manager()
        size = int(manager.metric("icon_size", 18))
        button.setIcon(manager.icon(icon, _BUTTON_ICON_ROLE.get(role, "text_primary"), size))
        button.setIconSize(QSize(size, size))

    # ---- theming ----------------------------------------------------------
    def _on_theme_changed(self, _name: str = "") -> None:
        manager = current_theme_manager()
        self.close_button.setIcon(manager.icon("action-close", "text_secondary", 16))
        self.close_button.setIconSize(QSize(16, 16))
        for button, icon, role in self._themed_buttons:
            self._paint_button_icon(button, icon, role)

    # ---- placement --------------------------------------------------------
    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self._centred:
            return
        self._centred = True
        parent = self.parentWidget()
        if parent is not None:
            anchor = parent.window().geometry()
            geometry = self.frameGeometry()
            geometry.moveCenter(anchor.center())
            self.move(geometry.topLeft())
