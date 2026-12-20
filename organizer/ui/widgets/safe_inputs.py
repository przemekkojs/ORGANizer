"""Combo and spin boxes that ignore the mouse wheel.

Scrolling a panel with the pointer over one of these must scroll the panel,
never change the setting under it. The event is ignored (even when the widget
has focus), so Qt hands it to the parent scroll area; keys still work.
"""
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QComboBox, QDoubleSpinBox, QSpinBox


class SafeComboBox(QComboBox):
    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        event.ignore()


class SafeSpinBox(QSpinBox):
    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        event.ignore()


class SafeDoubleSpinBox(QDoubleSpinBox):
    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        event.ignore()
