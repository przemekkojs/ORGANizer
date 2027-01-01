"""Left and right output peaks on a dB scale."""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QSizePolicy, QWidget

from organizer.ui.theming.manager import current_theme_manager

FLOOR_DB = -60.0
_MARKS = (-48, -36, -24, -12, -6, 0)
_FALL_DB = 2.0      # per update, so a peak can be read
_LABEL = 14


def _db(peak: float) -> float:
    if not math.isfinite(peak) or peak <= 0:
        return FLOOR_DB
    return min(0.0, max(FLOOR_DB, 20.0 * math.log10(peak)))


class StereoMeter(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(40)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._levels = (FLOOR_DB, FLOOR_DB)
        current_theme_manager().theme_changed.connect(self._theme_changed)

    def _theme_changed(self, *_args) -> None:
        self.update()

    def set_levels(self, left: float, right: float) -> None:
        """Linear peaks; a level falls back slowly."""
        self._levels = tuple(max(_db(new), old - _FALL_DB)
                             for new, old in zip((left, right), self._levels))
        self.update()

    def clear(self) -> None:
        self._levels = (FLOOR_DB, FLOOR_DB)
        self.update()

    def levels(self) -> tuple[float, float]:
        return self._levels

    def paintEvent(self, _event) -> None:
        colors = current_theme_manager()
        painter = QPainter(self)
        text_height = painter.fontMetrics().height()
        bar = (self.height() - text_height - 2) / 2
        width = self.width() - _LABEL - 12

        def x_of(db: float) -> float:
            return _LABEL + width * (db - FLOOR_DB) / -FLOOR_DB

        for row, (name, level) in enumerate(zip("LR", self._levels)):
            top = row * (bar + 2)
            painter.fillRect(QRectF(_LABEL, top, width, bar), colors.color("surface_elevated"))
            role = "error" if level > -1 else "warning" if level > -9 else "success"
            painter.fillRect(QRectF(_LABEL, top, x_of(level) - _LABEL, bar), colors.color(role))
            painter.setPen(colors.color("text_primary"))
            painter.drawText(QPointF(0, top + bar), name)
        painter.setPen(colors.color("text_secondary"))
        for mark in _MARKS:
            painter.drawText(QPointF(x_of(mark) - 10, self.height() - 2), str(mark))
