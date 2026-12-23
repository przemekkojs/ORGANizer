"""Popup with an endless bar, shown around work that blocks the UI thread."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from PySide6.QtCore import QEventLoop
from PySide6.QtWidgets import QApplication, QLabel, QProgressBar, QWidget

from organizer.ui.dialogs.base_dialog import BaseDialog

_active = False


class BusyDialog(BaseDialog):
    """Cannot be dismissed by the user; :func:`busy` closes it."""

    def __init__(self, message: str, parent: QWidget | None = None) -> None:
        super().__init__("Please wait", parent, modal=False)
        self.close_button.hide()
        label = QLabel(message, self.surface)
        label.setObjectName("dialog-message")
        progress = QProgressBar(self.surface)
        progress.setObjectName("busy-progress")
        progress.setTextVisible(False)
        progress.setRange(0, 0)
        self.content_layout.addWidget(label)
        self.content_layout.addWidget(progress)

    def reject(self) -> None:
        pass  # Esc must not hide the popup while the work goes on


def paint_now() -> None:
    """Let a just shown popup reach the screen before the UI thread blocks."""
    QApplication.processEvents(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)


@contextmanager
def busy(parent: QWidget, message: str) -> Iterator[None]:
    """Show the popup while the body runs.

    No popup for a hidden window, nor inside another ``busy`` block. The bar
    does not move while the body holds the UI thread.
    """
    global _active
    if _active or not parent.isVisible():
        yield
        return
    _active = True
    dialog = BusyDialog(message, parent)
    try:
        dialog.show()
        paint_now()
        yield
    finally:
        _active = False
        dialog.hide()
        dialog.deleteLater()
