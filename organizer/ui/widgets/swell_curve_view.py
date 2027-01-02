"""The curve of one swell box with a dot at the pedal's position."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from organizer.ui.theming.manager import current_theme_manager
from sound.expression import (DEFAULT_SWELL_DEPTH_DB, DEFAULT_SWELL_SHAPE,
                              MAX_SWELL_DEPTH_DB, swell_curve)

_MAX_VALUE = 127
_STEPS = 64
_FILL_ALPHA = 70
_DOT_RADIUS = 4.0


class SwellCurveView(QWidget):
    """Horizontal axis: CC 0..127; vertical: 0 down to -48 dB."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("swell-curve")
        self.setMinimumSize(140, 100)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._depth = DEFAULT_SWELL_DEPTH_DB
        self._shape = DEFAULT_SWELL_SHAPE
        self._value: int | None = None
        current_theme_manager().theme_changed.connect(self._theme_changed)

    def _theme_changed(self, *_args) -> None:
        self.update()

    def set_curve(self, depth_db: float, shape: str) -> None:
        self._depth, self._shape = float(depth_db), shape
        self.update()

    def set_value(self, value: int | None) -> None:
        """``None``: the pedal's position is unknown, the box is open."""
        self._value = value
        self.update()

    def curve(self) -> tuple[float, str]:
        return self._depth, self._shape

    def value(self) -> int | None:
        return self._value

    def paintEvent(self, _event) -> None:
        colors = current_theme_manager()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        painter.fillRect(area, colors.color("surface_elevated"))
        plot = area.adjusted(_DOT_RADIUS, _DOT_RADIUS, -_DOT_RADIUS, -_DOT_RADIUS)

        def point(p: float) -> QPointF:
            db = self._depth * (1.0 - swell_curve(self._shape, p))
            return QPointF(plot.left() + plot.width() * p,
                           plot.top() + plot.height() * db / MAX_SWELL_DEPTH_DB)

        painter.setPen(QPen(colors.color("border"), 1))
        painter.drawRect(plot)
        line = QPainterPath(point(0.0))
        for step in range(1, _STEPS + 1):
            line.lineTo(point(step / _STEPS))
        filled = QPainterPath(line)
        filled.lineTo(plot.bottomRight())
        filled.lineTo(plot.bottomLeft())
        filled.closeSubpath()
        accent = QColor(colors.color("accent"))
        soft = QColor(accent)
        soft.setAlpha(_FILL_ALPHA)
        painter.fillPath(filled, soft)
        painter.strokePath(line, QPen(accent, 2))

        painter.setPen(colors.color("text_secondary"))
        painter.drawText(plot.adjusted(3, 0, -3, -2),
                         Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom,
                         f"-{MAX_SWELL_DEPTH_DB:.0f} dB")
        value = _MAX_VALUE if self._value is None else self._value
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(accent)
        painter.drawEllipse(point(value / _MAX_VALUE), _DOT_RADIUS, _DOT_RADIUS)
