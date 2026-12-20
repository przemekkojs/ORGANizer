"""A thin status bar whose text is centred: a transient message for a while,
then the idle text (MIDI connection and scan state)."""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QLabel, QStatusBar

BAR_HEIGHT = 22


class CenteredStatusBar(QStatusBar):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setSizeGripEnabled(False)
        self.setFixedHeight(BAR_HEIGHT)
        self._idle = ""
        self._message = ""
        self._label = QLabel(self)
        self._label.setObjectName("status-message")
        self._label.setAlignment(Qt.AlignmentFlag.AlignHCenter
                                 | Qt.AlignmentFlag.AlignVCenter)
        self.addWidget(self._label, 1)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.clearMessage)

    def set_idle_text(self, text: str) -> None:
        self._idle = text
        if not self._message:
            self._label.setText(text)

    def showMessage(self, text: str, timeout_ms: int = 0) -> None:  # noqa: N802
        self._timer.stop()
        self._message = text
        self._label.setText(text or self._idle)
        if text and timeout_ms > 0:
            self._timer.start(timeout_ms)

    def clearMessage(self) -> None:  # noqa: N802
        self._timer.stop()
        self._message = ""
        self._label.setText(self._idle)

    def currentMessage(self) -> str:  # noqa: N802
        return self._message
