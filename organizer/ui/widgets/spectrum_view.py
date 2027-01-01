"""The live spectrum with the treble filter's curve over it."""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QWidget

from organizer.ui.theming.manager import current_theme_manager
from sound.treble import BAND_HIGH_HZ, BAND_LOW_HZ, FLOOR_DB, band_frequencies, response_db

_MARKS = ((100.0, "100"), (1000.0, "1k"), (10000.0, "10k"))
_GRID_DB = (0, -30, -60)
_CURVE_ZERO_DB = -15.0      # where the filter's 0 dB is drawn on the level scale


class SpectrumView(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(160)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._data: dict[str, tuple[float, ...]] = {}
        self._curve = (0.0,) * len(band_frequencies())
        current_theme_manager().theme_changed.connect(self._theme_changed)

    def _theme_changed(self, *_args) -> None:
        self.update()

    def set_data(self, dry, wet) -> None:
        self._data = {name: tuple(values) for name, values in (("dry", dry), ("wet", wet))
                      if values}
        self.update()

    def clear(self) -> None:
        self.set_data((), ())

    def lines(self) -> tuple[str, ...]:
        return tuple(self._data)

    def set_filter(self, hz: float, cut_db: float, sample_rate: int) -> None:
        self._curve = tuple(response_db(f, hz, cut_db, sample_rate) for f in band_frequencies())
        self.update()

    def curve(self) -> tuple[float, ...]:
        return self._curve

    def paintEvent(self, _event) -> None:
        colors = current_theme_manager()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        painter.fillRect(area, colors.color("surface_elevated"))
        text_height = painter.fontMetrics().height()
        plot = area.adjusted(0, 0, 0, -text_height)

        def x_of(freq: float) -> float:
            return plot.left() + plot.width() * math.log(freq / BAND_LOW_HZ) / math.log(
                BAND_HIGH_HZ / BAND_LOW_HZ)

        def y_of(db: float) -> float:
            db = min(0.0, max(FLOOR_DB, db))
            return plot.top() + plot.height() * db / FLOOR_DB

        painter.setPen(QPen(colors.color("border"), 1))
        for db in _GRID_DB:
            painter.drawLine(QPointF(plot.left(), y_of(db)), QPointF(plot.right(), y_of(db)))
            painter.setPen(colors.color("text_secondary"))
            painter.drawText(QPointF(plot.left() + 3, y_of(db) + text_height - 3), f"{db} dB")
            painter.setPen(QPen(colors.color("border"), 1))
        for freq, label in _MARKS:
            painter.setPen(QPen(colors.color("border"), 1))
            painter.drawLine(QPointF(x_of(freq), plot.top()), QPointF(x_of(freq), plot.bottom()))
            painter.setPen(colors.color("text_secondary"))
            painter.drawText(QPointF(x_of(freq) - 10, area.bottom() - 3), label)

        frequencies = band_frequencies()
        for name, role in (("wet", "info"), ("dry", "accent")):
            if name in self._data:
                painter.setPen(QPen(colors.color(role), 1.5))
                painter.drawPolyline(QPolygonF(
                    [QPointF(x_of(f), y_of(db)) for f, db in zip(frequencies, self._data[name])]))
        painter.setPen(QPen(colors.color("warning"), 2, Qt.PenStyle.DashLine))
        painter.drawPolyline(QPolygonF(
            [QPointF(x_of(f), y_of(_CURVE_ZERO_DB + db))
             for f, db in zip(frequencies, self._curve)]))
