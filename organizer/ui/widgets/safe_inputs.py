"""Combo boxes, spin boxes and sliders that ignore the mouse wheel.

Scrolling a panel with the pointer over one of these must scroll the panel,
never change the setting under it. The event is ignored (even when the widget
has focus), so Qt hands it to the parent scroll area; keys still work.
"""
from PySide6.QtGui import QMouseEvent, QWheelEvent
from PySide6.QtWidgets import QComboBox, QDoubleSpinBox, QSlider, QSpinBox


class SafeComboBox(QComboBox):
    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        event.ignore()


# The spin box's inner line edit ignores the QSS padding, so its text sat flush
# against the border while combo box and line edit text is inset. This extra
# left margin puts it where a combo box's text starts (the theme's 8 px padding).
SPIN_TEXT_INSET = 6


class SafeSpinBox(QSpinBox):
    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.lineEdit().setTextMargins(SPIN_TEXT_INSET, 0, 0, 0)

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        event.ignore()


class SafeDoubleSpinBox(QDoubleSpinBox):
    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.lineEdit().setTextMargins(SPIN_TEXT_INSET, 0, 0, 0)

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        event.ignore()


class SafeSlider(QSlider):
    """Also returns to 0 on a double click."""

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        event.ignore()

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self.setValue(0)
        event.accept()


def disable_item(combo: QComboBox, index: int) -> None:
    """Show an entry that cannot be chosen (its text says why)."""
    combo.model().item(index).setEnabled(False)
