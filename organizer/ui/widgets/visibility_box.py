"""A widget that tells when it comes into view and when it leaves."""
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget


class VisibilityBox(QWidget):
    visibility_changed = Signal(bool)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.visibility_changed.emit(True)

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self.visibility_changed.emit(False)
