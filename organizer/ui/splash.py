"""Small always-on-top startup window: logo, name and copyright.

Always uses the Midnight palette, whatever theme is active. It has no close or
minimize buttons and ignores close requests, but can be dragged with the mouse.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QFont, QIcon, QPainter, QPen, QColor
from PySide6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget

from organizer.ui.theming.theme import ThemeError, load_theme

THEMES_DIR = Path(__file__).resolve().parents[1] / "themes"
LOGO_PATH = Path(__file__).resolve().parent / "favicon.ico"
COPYRIGHT_TEXT = "© Przemysław Kojs 2026"
SIZE = (320, 180)

_FALLBACK = {"surface": "#171B21", "border": "#2B323B", "text_primary": "#D5DAE0",
             "text_secondary": "#8A93A0"}


def _midnight_colors() -> dict:
    try:
        return {**_FALLBACK, **load_theme(THEMES_DIR, "midnight").colors}
    except (ThemeError, OSError):
        return dict(_FALLBACK)


class SplashWindow(QWidget):
    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.CustomizeWindowHint,
        )
        self.setObjectName("startup-splash")
        self._colors = _midnight_colors()
        self._drag_offset: QPoint | None = None
        self._closing_allowed = False
        self.setFixedSize(*SIZE)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(6)
        layout.addStretch(1)

        self.logo_label = QLabel(self)
        self.logo_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon = QIcon(str(LOGO_PATH))
        if not icon.isNull():
            self.logo_label.setPixmap(icon.pixmap(64, 64))
        layout.addWidget(self.logo_label)

        self.title_label = QLabel("ORGANizer", self)
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        font = QFont(self.title_label.font())
        font.setPointSize(20)
        font.setBold(True)
        self.title_label.setFont(font)
        layout.addWidget(self.title_label)

        self.copyright_label = QLabel(COPYRIGHT_TEXT, self)
        self.copyright_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.copyright_label)
        layout.addStretch(1)

        self.title_label.setStyleSheet(f"color: {self._colors['text_primary']};")
        self.copyright_label.setStyleSheet(f"color: {self._colors['text_secondary']};")

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt API)
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(self._colors["surface"]))
        painter.setPen(QPen(QColor(self._colors["border"]), 1))
        painter.drawRect(self.rect().adjusted(0, 0, -1, -1))

    def show_centered(self) -> None:
        screen = QApplication.primaryScreen()
        if screen is not None:
            self.move(screen.availableGeometry().center() - self.rect().center())
        self.show()
        self.raise_()
        QApplication.processEvents()

    def dismiss(self) -> None:
        """Programmatic close; user close requests are ignored."""
        self._closing_allowed = True
        self.close()

    def closeEvent(self, event) -> None:  # noqa: N802 (Qt API)
        if self._closing_allowed:
            event.accept()
        else:
            event.ignore()

    def mousePressEvent(self, event) -> None:  # noqa: N802 (Qt API)
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 (Qt API)
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 (Qt API)
        self._drag_offset = None
