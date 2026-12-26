"""Large touch-friendly toggle button and read-only indicator row for the Console."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPen, QRadialGradient
from PySide6.QtWidgets import (
    QAbstractButton,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from organizer.ui.console_layout import (
    INDICATOR_SPACING,
    MIN_INDICATOR,
    SWITCH_SIZE,
    TOGGLE_MARGIN,
    min_toggle_width,
    toggle_height,
)
from organizer.ui.console_sizes import ButtonSize, largest_font_px, size_spec
from organizer.ui.theming.manager import current_theme_manager

# Names every size must fit (the longest voices the Console has to show).
REFERENCE_LABELS = ("Lieblich gedackt 16'", "Trompette harmonique 8'")
# Compact lamps: dots of this diameter wrapped over the tile's top edge.
DOT_SIZE = 4
DOT_SPACING = 1
MIN_FONT_PX = 6
LAYOUT_SPACING = 2  # gap between the lamp rows and the name label
_font_cache: dict[tuple, int] = {}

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

# "On" fill of a register toggle by voice type (flute darkest ... string
# lightest), couplers by octave (grays: super lightest, sub darkest);
# anything else (cancelers) uses "toggle_on".
ON_ROLES = {
    "flute": "toggle_on_flute",
    "principal": "toggle_on_principal",
    "string": "toggle_on_string",
    "mixture": "toggle_on_mixture",
    "reed": "toggle_on_reed",
    "coupler-super": "toggle_on_coupler_super",
    "coupler": "toggle_on_coupler",
    "coupler-sub": "toggle_on_coupler_sub",
    "coupler-bass": "toggle_on_coupler_bass",
    "coupler-melody": "toggle_on_coupler_melody",
}


def contrast_ratio(a: QColor, b: QColor) -> float:
    """WCAG 2 contrast ratio of two colors (1.0 .. 21.0)."""
    def luminance(color: QColor) -> float:
        def channel(value: int) -> float:
            v = value / 255
            return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
        return (
            0.2126 * channel(color.red())
            + 0.7152 * channel(color.green())
            + 0.0722 * channel(color.blue())
        )
    high, low = sorted((luminance(a), luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def coupler_variant(octave_shift: int, mode: str = "all") -> str:
    """ON_ROLES variant of a coupler: +12 super, -12 sub, otherwise plain."""
    if mode != "all":
        return f"coupler-{mode}"
    if octave_shift > 0:
        return "coupler-super"
    if octave_shift < 0:
        return "coupler-sub"
    return "coupler"

DIM_MIX = 0.20  # share of the type color in an unlit typed toggle's fill
CORE_RATIO = 0.62  # lamp core diameter relative to the widget; the rest is glow


class _Indicator(QWidget):
    """Tiny read-only round lamp; no text, no border."""

    def __init__(self, name: str, kind: str, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName(name)
        self.setProperty("kind", kind)
        self.setProperty("checked", False)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setFixedSize(MIN_INDICATOR, MIN_INDICATOR)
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
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        manager = current_theme_manager()
        # Lamps are monochrome: the theme background when off, its inversion
        # when lit (a General that would light it but is not active: halfway).
        off = QColor(manager.color("background"))
        color = QColor(255 - off.red(), 255 - off.green(), 255 - off.blue())
        rect = QRectF(0, 0, self.width(), self.height())
        core = rect.width() * CORE_RATIO
        core_rect = QRectF(
            (rect.width() - core) / 2, (rect.height() - core) / 2, core, core
        )
        painter.setPen(Qt.PenStyle.NoPen)
        if self._checked:
            # LED: soft halo, saturated core and a small bright highlight.
            halo = QRadialGradient(rect.center(), rect.width() / 2)
            glow = QColor(color)
            glow.setAlpha(150)
            halo.setColorAt(0.35, glow)
            clear = QColor(color)
            clear.setAlpha(0)
            halo.setColorAt(1.0, clear)
            painter.setBrush(halo)
            painter.drawEllipse(rect)
            painter.setBrush(color)
            painter.drawEllipse(core_rect)
            spot = QColor(color.lighter(190))
            spot.setAlpha(200)
            painter.setBrush(spot)
            size = core * 0.28
            painter.drawEllipse(
                QRectF(core_rect.left() + core * 0.12, core_rect.top() + core * 0.1,
                       size, size)
            )
            return
        # Off: dimmest shade; hint: a General would light it but is not active.
        if self._hint:
            off = QColor(
                (off.red() + color.red()) // 2,
                (off.green() + color.green()) // 2,
                (off.blue() + color.blue()) // 2,
            )
        painter.setBrush(off)
        painter.drawEllipse(core_rect)


class IndicatorRow(QWidget):
    """ReedActive, MixtureActive, Crescendo, then one indicator per General."""

    def __init__(self, general_count: int, parent=None, dots: bool = False) -> None:
        super().__init__(parent)
        self.setObjectName("console-indicators")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._dots = dots
        layout = None
        if not dots:
            layout = QHBoxLayout(self)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(INDICATOR_SPACING)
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
            if layout is not None:
                layout.addWidget(item)
            else:
                item.setParent(self)
        if layout is not None:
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

    def arrange_dots(self, width: int) -> int:
        """Compact mode: wrap ``DOT_SIZE`` dots into rows of ``width``; returns
        the height used (the row widget is resized to it)."""
        step = DOT_SIZE + DOT_SPACING
        per_row = max(1, (width + DOT_SPACING) // step)
        for index, item in enumerate(self.indicators):
            item.setFixedSize(DOT_SIZE, DOT_SIZE)
            item.move((index % per_row) * step, (index // per_row) * step)
        rows = -(-len(self.indicators) // per_row)
        height = rows * step - DOT_SPACING
        self.setFixedSize(width, height)
        return height


class ConsoleToggle(QWidget):
    clicked_toggle = Signal()

    def __init__(
        self, title: str, role: str, general_count: int, parent=None,
        variant: str | None = None,
        size: ButtonSize = ButtonSize.MEDIUM,
    ) -> None:
        super().__init__(parent)
        self._size = size
        self._title = title
        self.setObjectName(f"console-{role}")
        self.setProperty("role", role)
        self.setProperty("variant", variant)
        self._variant = variant
        self._min_width = min_toggle_width(general_count, size)
        self.setProperty("checked", False)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._checked = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(TOGGLE_MARGIN, TOGGLE_MARGIN, TOGGLE_MARGIN, TOGGLE_MARGIN)
        layout.setSpacing(LAYOUT_SPACING)
        self.indicators = IndicatorRow(
            general_count, dots=size_spec(size).dot_lamps
        )
        layout.addWidget(self.indicators)
        self.name_label = QLabel(title)
        self.name_label.setObjectName("console-name")
        self.name_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.name_label.setWordWrap(True)
        self.name_label.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )
        layout.addWidget(self.name_label, 1)
        self.setMinimumSize(self._min_width, toggle_height(self._min_width, size))
        if size_spec(size).dot_lamps:
            self.setToolTip(title)  # the 45 px label may be tiny: full name here
        self._apply_label_color()
        current_theme_manager().theme_changed.connect(self._on_theme_changed)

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
        self._apply_label_color()
        self.update()

    def on_color(self) -> QColor:
        manager = current_theme_manager()
        return QColor(manager.color(ON_ROLES.get(self._variant or "", "toggle_on")))

    def is_typed(self) -> bool:
        return (self._variant or "") in ON_ROLES

    def fill_color(self) -> QColor:
        """Lit: the type color. Unlit typed toggles: a dim tint of it."""
        manager = current_theme_manager()
        base = QColor(manager.color("surface_elevated"))
        if self._checked:
            return self.on_color()
        if not self.is_typed():
            return base
        accent = self.on_color()
        mix = lambda a, b: round(a * (1 - DIM_MIX) + b * DIM_MIX)  # noqa: E731
        return QColor(
            mix(base.red(), accent.red()),
            mix(base.green(), accent.green()),
            mix(base.blue(), accent.blue()),
        )

    def _apply_label_color(self) -> None:
        """Label color with the higher WCAG contrast on the current fill."""
        manager = current_theme_manager()
        fill = self.fill_color()
        light = QColor(manager.color("text_primary"))
        dark = QColor(manager.color("text_on_accent"))
        best = max((light, dark), key=lambda c: contrast_ratio(c, fill))
        self.name_label.setStyleSheet(f"color: {best.name()};")

    def _on_theme_changed(self, *_args) -> None:
        self._apply_label_color()
        self.update()

    def set_scale(self, width: int, height: int) -> None:
        """Size the tile for its preset: Medium is 3:2, Compact and Large are
        square; the height always follows the (clamped) width.

        ``height`` is accepted so callers can pass a ``LayoutPlan``'s
        ``(toggle_w, toggle_h)`` pair, but it is ignored.
        """
        del height
        width = max(width, self._min_width)
        height = toggle_height(width, self._size)
        self.setFixedSize(width, height)
        count = len(self.indicators.indicators)
        inner = width - 2 * TOGGLE_MARGIN
        if size_spec(self._size).dot_lamps:
            self._indicator_height = self.indicators.arrange_dots(inner)
        else:
            room = (inner - (count - 1) * INDICATOR_SPACING) // count
            wanted = max(MIN_INDICATOR, min(width, height) // 9 + 4)
            lamp = max(MIN_INDICATOR, min(wanted, room))
            self.indicators.set_indicator_size(lamp)
            self._indicator_height = lamp
        label_height = (
            height - 2 * TOGGLE_MARGIN - self._indicator_height - LAYOUT_SPACING
        )
        font = self.name_label.font()
        px = self._label_font_px(font, inner, label_height)
        # A word wider than the tile (a long keyboard name in a coupler label)
        # would be clipped: this tile alone shrinks until its words fit.
        words = self._title.split()
        while px > MIN_FONT_PX:
            font.setPixelSize(px)
            metrics = QFontMetrics(font)
            if all(metrics.horizontalAdvance(word) <= inner for word in words):
                break
            px -= 1
        font.setPixelSize(px)
        self.name_label.setFont(font)

    def indicators_height(self) -> int:
        """Pixel height of the lamp rows at the current scale."""
        return getattr(self, "_indicator_height", 0)

    @staticmethod
    def _label_font_px(font, width: int, height: int) -> int:
        """Largest pixel size at which both reference names wrap inside
        ``width`` x ``height``; one value per (family, size) so every tile of
        a preset shares one font."""
        key = (font.family(), width, height)
        cached = _font_cache.get(key)
        if cached is not None:
            return cached
        probe = font

        def fits(px: int) -> bool:
            probe.setPixelSize(px)
            metrics = QFontMetrics(probe)
            for text in REFERENCE_LABELS:
                rect = metrics.boundingRect(
                    QRect(0, 0, width, 10000),
                    Qt.TextFlag.TextWordWrap.value | Qt.AlignmentFlag.AlignCenter.value,
                    text,
                )
                if rect.width() > width or rect.height() > height:
                    return False
            return True

        _font_cache[key] = largest_font_px(fits)
        return _font_cache[key]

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
            self.fill_color()
        )
        # Typed registers keep a border in their type color, lit or not.
        painter.setPen(
            QPen(self.on_color(), 2) if self.is_typed()
            else QPen(manager.color("border"), 1)
        )
        radius = manager.metric("radius_button", 6)
        painter.drawRoundedRect(
            QRectF(0.5, 0.5, self.width() - 1, self.height() - 1), radius, radius
        )

# (kind, letter, tooltip): the six switch tiles in display order.
SWITCHES = (
    ("reed", "R", "Reeds off"),
    ("mixture", "M", "Mixtures off"),
    ("anches", "A", "Anches"),
    ("fonds", "F", "Fonds"),
    ("couplers", "C", "Couplers"),
    ("octaves", "O", "Octaves"),
)


class GroupSwitchTile(QAbstractButton):
    """R/M/A/F/C/O switch: a fixed 30x30 square with one letter and no lamps.

    Checked fills with the ``toggle_on`` role (R/M: engaged, A/F: the group
    sounds), unchecked with ``surface_elevated``; the letter takes whichever
    text role contrasts more. ``clicked_toggle`` fires on a user click so the
    Console can route it through the model before the tile is re-synced.
    """

    clicked_toggle = Signal()

    def __init__(self, letter: str, parent=None) -> None:
        super().__init__(parent)
        self.setText(letter)
        self.setCheckable(True)
        self.setFixedSize(SWITCH_SIZE, SWITCH_SIZE)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.clicked.connect(lambda _checked=False: self.clicked_toggle.emit())
        current_theme_manager().theme_changed.connect(self.update)

    def set_checked(self, value: bool) -> None:
        """Show ``value`` without emitting ``toggled``."""
        value = bool(value)
        if value == self.isChecked():
            return
        self.blockSignals(True)
        self.setChecked(value)
        self.blockSignals(False)
        self.update()

    def fill_color(self) -> QColor:
        manager = current_theme_manager()
        return QColor(
            manager.color("toggle_on" if self.isChecked() else "surface_elevated")
        )

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        manager = current_theme_manager()
        fill = self.fill_color()
        painter.setBrush(fill)
        painter.setPen(QPen(manager.color("border"), 1))
        radius = manager.metric("radius_button", 6)
        painter.drawRoundedRect(
            QRectF(0.5, 0.5, self.width() - 1, self.height() - 1), radius, radius
        )
        light = QColor(manager.color("text_primary"))
        dark = QColor(manager.color("text_on_accent"))
        painter.setPen(max((light, dark), key=lambda c: contrast_ratio(c, fill)))
        font = painter.font()
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.text())


class ArrowButton(QPushButton):
    """Icon-only ``<`` / ``>`` button of a Console group header.

    The icon follows the theme (``theme_changed`` reaches a bound method, so
    the connection dies with the button when the Console is rebuilt).
    """

    def __init__(self, icon_name: str, tooltip: str, parent=None) -> None:
        super().__init__(parent)
        self._icon_name = icon_name
        self.setToolTip(tooltip)
        self.setAccessibleName(tooltip)
        self.setIconSize(QSize(14, 14))
        self._apply_icon()
        current_theme_manager().theme_changed.connect(self._apply_icon)

    def _apply_icon(self, *_args) -> None:
        manager = current_theme_manager()
        color = "text_primary" if self.isEnabled() else "text_secondary"
        self.setIcon(manager.icon(self._icon_name, color, 14))

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() == QEvent.Type.EnabledChange:
            self._apply_icon()
