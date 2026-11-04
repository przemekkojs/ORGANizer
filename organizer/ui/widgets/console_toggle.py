"""Large touch-friendly toggle button and read-only indicator row for the Console."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from organizer.ui.console_layout import MIN_TOGGLE
from organizer.ui.theming.manager import current_theme_manager

# Colors are semantic theme roles (see organizer/themes/*/colors.json), read at
# paint time so a runtime theme switch only needs a repaint. Main toggle: hand
# register ("toggle_on"). Cubes: Reed/Mixture/Crescendo/General (the General is
# dimmed when it would set the register but is not the active one).
CUBE_ROLES = {
    "reed": "indicator_reed",
    "mixture": "indicator_mixture",
    "crescendo": "indicator_crescendo",
    "general": "indicator_general",
}


class _Indicator(QWidget):
    """Tiny read-only checkbox-like square; no text."""

    def __init__(self, name: str, kind: str, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName(name)
        self.setProperty("kind", kind)
        self.setProperty("checked", False)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setFixedSize(10, 10)
        self.setProperty("hint", False)
        self._checked = False
        self._hint = False
        current_theme_manager().theme_changed.connect(self.update)

    def isChecked(self) -> bool:
        return self._checked

    def isHint(self) -> bool:
        return self._hint

    def set_checked(self, value: bool, hint: bool = False) -> None:
        value = bool(value)
        hint = bool(hint) and not value
        if value == self._checked and hint == self._hint:
            return
        self._checked = value
        self._hint = hint
        self.setProperty("checked", value)
        self.setProperty("hint", hint)
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        manager = current_theme_manager()
        color = QColor(manager.color(CUBE_ROLES.get(self.property("kind"), "toggle_on")))
        painter.setPen(QPen(color, 1))
        if self._checked:
            painter.setBrush(color)
        elif self._hint:
            color.setAlpha(80)
            painter.setBrush(color)
        else:
            painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(0, 0, self.width() - 1, self.height() - 1)


class IndicatorRow(QWidget):
    """ReedActive, MixtureActive, Crescendo, then one indicator per General."""

    def __init__(self, general_count: int, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("console-indicators")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        layout.addStretch(1)
        self.reed = _Indicator("indicator-reed", "reed")
        self.mixture = _Indicator("indicator-mixture", "mixture")
        self.crescendo = _Indicator("indicator-crescendo", "crescendo")
        self.generals = [
            _Indicator(f"indicator-general-{i}", "general")
            for i in range(general_count)
        ]
        self.indicators = [self.reed, self.mixture, self.crescendo, *self.generals]
        for item in self.indicators:
            layout.addWidget(item)
        layout.addStretch(1)

    def set_states(
        self,
        reed: bool,
        mixture: bool,
        crescendo: bool,
        generals: list[bool],
        general_hints: list[bool] | None = None,
    ) -> None:
        self.reed.set_checked(reed)
        self.mixture.set_checked(mixture)
        self.crescendo.set_checked(crescendo)
        for index, item in enumerate(self.generals):
            hint = (
                general_hints[index]
                if general_hints is not None and index < len(general_hints)
                else False
            )
            item.set_checked(
                generals[index] if index < len(generals) else False, hint
            )

    def set_indicator_size(self, size: int) -> None:
        for item in self.indicators:
            item.setFixedSize(size, size)


class ConsoleToggle(QWidget):
    clicked_toggle = Signal()

    def __init__(self, title: str, role: str, general_count: int, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName(f"console-{role}")
        self.setProperty("role", role)
        self.setProperty("checked", False)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._checked = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(3, 3, 3, 3)
        layout.setSpacing(2)
        self.indicators = IndicatorRow(general_count)
        layout.addWidget(self.indicators)
        self.name_label = QLabel(title)
        self.name_label.setObjectName("console-name")
        self.name_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.name_label.setWordWrap(True)
        self.name_label.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )
        layout.addWidget(self.name_label, 1)
        self.setMinimumSize(MIN_TOGGLE, MIN_TOGGLE)
        current_theme_manager().theme_changed.connect(self.update)

    def isChecked(self) -> bool:
        return self._checked

    def set_checked(self, value: bool) -> None:
        value = bool(value)
        if value == self._checked:
            return
        self._checked = value
        self.setProperty("checked", value)
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def set_scale(self, width: int, height: int) -> None:
        width = max(width, MIN_TOGGLE)
        height = max(height, MIN_TOGGLE)
        self.setFixedSize(width, height)
        font = self.name_label.font()
        font.setPixelSize(max(8, min(width, height) // 7))
        self.name_label.setFont(font)
        self.indicators.set_indicator_size(max(6, min(width, height) // 9))

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            event.accept()
            self.clicked_toggle.emit()
        else:
            super().mousePressEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        manager = current_theme_manager()
        painter.setBrush(
            manager.color("toggle_on" if self._checked else "surface_elevated")
        )
        painter.setPen(QPen(manager.color("border"), 1))
        radius = manager.metric("radius_button", 6)
        painter.drawRoundedRect(
            QRectF(0.5, 0.5, self.width() - 1, self.height() - 1), radius, radius
        )
