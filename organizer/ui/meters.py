"""Resource meters: logic free of widget code (sampler, colour state, layout;
unit-testable without a QApplication) and, below it, the meters widget."""
from __future__ import annotations

import math
from dataclasses import dataclass

import edition

FALLBACK_RAM_BYTES = 32 * 1024**3
FALLBACK_CORES = 8
WARN_AT = 0.60
HIGH_AT = 0.85
_GB = 1024**3


def level_state(fraction: float) -> str:
    fraction = min(1.0, max(0.0, fraction))
    if fraction >= HIGH_AT:
        return "high"
    if fraction >= WARN_AT:
        return "warn"
    return "ok"


@dataclass(frozen=True)
class Reading:
    fraction: float
    text: str


def _ram_reading(used: float, total: float) -> Reading:
    fraction = min(1.0, max(0.0, used / total)) if total > 0 else 0.0
    return Reading(fraction, f"RAM {used / _GB:.1f} / {total / _GB:.1f} GB")


class ResourceSampler:
    def __init__(self, psutil_module=None):
        if psutil_module is None:
            try:
                import psutil as psutil_module
            except Exception:
                psutil_module = None
        self._psutil = psutil_module

    def ram(self) -> Reading:
        try:
            mem = self._psutil.virtual_memory()
            total = float(mem.total)
            if total <= 0:
                raise ValueError("total")
            return _ram_reading(float(mem.used), total)
        except Exception:
            return _ram_reading(0.0, float(FALLBACK_RAM_BYTES))

    def cores(self) -> int:
        try:
            count = self._psutil.cpu_count()
            if count is not None and int(count) > 0:
                return int(count)
        except Exception:
            pass
        return FALLBACK_CORES

    def cpu(self) -> Reading:
        cores = self.cores()
        try:
            percent = float(self._psutil.cpu_percent(interval=None))
        except Exception:
            percent = 0.0
        fraction = min(1.0, max(0.0, percent / 100.0))
        return Reading(fraction, f"CPU {percent:.0f}% of {cores} cores")


def poly_reading(active_pipes: int, max_polyphony: int) -> Reading:
    fraction = 0.0
    if max_polyphony > 0:
        fraction = min(1.0, max(0.0, active_pipes / max_polyphony))
    return Reading(fraction, f"Polyphony {active_pipes} / {max_polyphony}")


def level_reading(peak: float) -> Reading:
    """The output level bar: full scale at 0 dBFS, text in dBFS."""
    peak = max(0.0, float(peak))
    fraction = min(1.0, peak)
    if peak <= 0.0:
        return Reading(0.0, "Level -inf")
    return Reading(fraction, f"Level {20.0 * math.log10(peak):.1f} dBFS")


@dataclass(frozen=True)
class MeterLayout:
    x: int
    bar_width: int


def meter_layout(menubar_width: int, left_limit: int, right_limit: int,
                 preferred_bar_width: int = 90, min_bar_width: int = 40,
                 spacing: int = 10, bars: int = 3,
                 extra: int = 0) -> MeterLayout | None:
    """``extra``: fixed width after the last bar (the limiter lamp and its gap)."""
    available = right_limit - left_limit
    gaps = spacing * (bars - 1)
    bar = min(preferred_bar_width, (available - gaps - extra) // bars)
    if bar < min_bar_width:
        return None
    width = bars * bar + gaps + extra
    x = (menubar_width - width) // 2
    x = max(left_limit, min(x, right_limit - width))
    return MeterLayout(x, bar)


# ---- Qt widget --------------------------------------------------------------

from PySide6.QtCore import QRectF, Qt, QTimer  # noqa: E402
from PySide6.QtGui import QColor, QFont, QPainter  # noqa: E402
from PySide6.QtWidgets import QWidget  # noqa: E402

from organizer.ui.theming.manager import current_theme_manager  # noqa: E402

_STATE_ROLE = {"ok": "success", "warn": "warning", "high": "error"}
_NAMES = ("RAM", "CPU", "POLY", "LEVEL")
BAR_HEIGHT = 16
LAMP_SIZE = BAR_HEIGHT
BAR_SPACING = 10
SAMPLE_INTERVAL_MS = 1000


class ResourceMeters(QWidget):
    """RAM / CPU / POLY / LEVEL bars and the limiter lamp for the menu bar;
    transparent to the mouse."""

    def __init__(self, sound_service, sampler: ResourceSampler | None = None,
                 parent=None) -> None:
        super().__init__(parent)
        self._service = sound_service
        self._sampler = sampler or ResourceSampler()
        self.bar_width = 0
        self.readings: dict[str, Reading] = {
            "RAM": Reading(0.0, "RAM"),
            "CPU": Reading(0.0, "CPU"),
        }
        # Without a sound engine there are no pipes, level or limiter.
        self._names = _NAMES if edition.sound() else _NAMES[:2]
        self._lamp = BAR_SPACING + LAMP_SIZE if edition.sound() else 0
        if edition.sound():
            self.readings["POLY"] = poly_reading(0, self._max_polyphony())
            self.readings["LEVEL"] = level_reading(0.0)
        self.limiter_lit = False
        self.setObjectName("resource-meters")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setFixedHeight(BAR_HEIGHT)
        self.hide()
        self._timer = QTimer(self)
        self._timer.setInterval(SAMPLE_INTERVAL_MS)
        self._timer.timeout.connect(self.sample_now)
        sound_service.stats_changed.connect(self._on_stats)
        sound_service.level_changed.connect(self._on_level)
        sound_service.limiter_changed.connect(self._on_limiter)
        current_theme_manager().theme_changed.connect(self._on_theme_changed)
        self.sample_now()
        self._timer.start()

    def _on_theme_changed(self, *_args) -> None:
        self.update()

    def tooltip_at(self, x: int) -> str | None:
        """Tooltip text for ``x`` in widget coordinates; None in gaps/outside."""
        if self.bar_width <= 0 or x < 0:
            return None
        step = self.bar_width + BAR_SPACING
        index, offset = divmod(x, step)
        if self._lamp and index == len(self._names):
            if offset >= LAMP_SIZE:
                return None
            return "Limiter active" if self.limiter_lit else "Limiter idle"
        if index >= len(self._names) or offset >= self.bar_width:
            return None
        return self.readings[self._names[index]].text

    def _max_polyphony(self) -> int:
        return min(int(getattr(self._service.settings, "max_polyphony", 0)),
                   edition.MAX_POLYPHONY)

    def set_sampling(self, active: bool) -> None:
        if active:
            if not self._timer.isActive():
                self._timer.start()
                self.sample_now()
        else:
            self._timer.stop()

    def sample_now(self) -> None:
        self.readings["RAM"] = self._sampler.ram()
        self.readings["CPU"] = self._sampler.cpu()
        self._update_poly(self._service.active_pipes)
        self._update_level(self._service.level)
        self.limiter_lit = bool(self._service.limiter_active)
        self.update()

    def _update_poly(self, active_pipes: int) -> None:
        if "POLY" not in self._names:
            return
        running = self._service.status == "running"
        self.readings["POLY"] = poly_reading(
            int(active_pipes) if running else 0, self._max_polyphony())

    def _update_level(self, peak: float) -> None:
        if "LEVEL" not in self._names:
            return
        running = self._service.status == "running"
        self.readings["LEVEL"] = level_reading(peak if running else 0.0)

    def _on_level(self, peak: float) -> None:
        self._update_level(peak)
        self.update()

    def _on_limiter(self, active: bool) -> None:
        self.limiter_lit = bool(active)
        self.update()

    def _on_stats(self, active_pipes: int, _underruns: int = 0) -> None:
        self._update_poly(active_pipes)
        self.update()

    def place(self, menubar_width: int, left_limit: int, right_limit: int) -> None:
        layout = meter_layout(menubar_width, left_limit, right_limit,
                              spacing=BAR_SPACING, bars=len(self._names),
                              extra=self._lamp)
        if layout is None:
            self.hide()
            return
        self.bar_width = layout.bar_width
        width = (len(self._names) * layout.bar_width
                 + (len(self._names) - 1) * BAR_SPACING + self._lamp)
        parent = self.parentWidget()
        height = parent.height() if parent is not None else BAR_HEIGHT
        self.setGeometry(layout.x, max(0, (height - BAR_HEIGHT) // 2), width, BAR_HEIGHT)
        self.show()

    def paintEvent(self, _event) -> None:  # noqa: N802
        if self.bar_width <= 0:
            return
        manager = current_theme_manager()
        track = manager.color("surface_elevated")
        border = manager.color("border")
        text = manager.color("text_primary")
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        font = QFont(self.font())
        font.setPixelSize(10)
        painter.setFont(font)
        for index, name in enumerate(self._names):
            reading = self.readings[name]
            rect = QRectF(index * (self.bar_width + BAR_SPACING), 0,
                          self.bar_width, BAR_HEIGHT).adjusted(0.5, 0.5, -0.5, -0.5)
            painter.setPen(border)
            painter.setBrush(track)
            painter.drawRoundedRect(rect, 3, 3)
            if reading.fraction > 0:
                fill = QColor(manager.color(_STATE_ROLE[level_state(reading.fraction)]))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(fill)
                painter.drawRoundedRect(
                    QRectF(rect.x(), rect.y(), rect.width() * reading.fraction, rect.height()),
                    3, 3)
            painter.setPen(text)
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, name)
        if not self._lamp:
            painter.end()
            return
        lamp = QRectF(len(self._names) * (self.bar_width + BAR_SPACING), 0,
                      LAMP_SIZE, BAR_HEIGHT).adjusted(2.5, 2.5, -2.5, -2.5)
        painter.setPen(border)
        painter.setBrush(QColor(manager.color("error" if self.limiter_lit else "surface_elevated")))
        painter.drawEllipse(lamp)
        painter.end()
