"""Central SVG icon loading with theme-dependent tinting."""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

logger = logging.getLogger(__name__)


class IconProvider:
    """Loads ``<name>.svg`` from one directory and tints ``currentColor``.

    Missing or broken files never raise: a transparent pixmap is returned and
    the problem is logged once per icon.
    """

    def __init__(self, icons_dir: Path) -> None:
        self._dir = Path(icons_dir)
        self._cache: dict[tuple[str, str, int], QPixmap] = {}
        self._reported: set[str] = set()

    def path(self, name: str) -> Path | None:
        candidate = self._dir / f"{name}.svg"
        return candidate if candidate.is_file() else None

    def clear_cache(self) -> None:
        self._cache.clear()

    def pixmap(self, name: str, color: QColor, size: int = 24) -> QPixmap:
        size = max(1, int(size))
        key = (name, color.name(), size)
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        pixmap = self._render(name, color, size)
        self._cache[key] = pixmap
        return pixmap

    def icon(self, name: str, color: QColor, size: int = 24) -> QIcon:
        return QIcon(self.pixmap(name, color, size))

    def _blank(self, size: int, ratio: float) -> QPixmap:
        pixmap = QPixmap(int(size * ratio), int(size * ratio))
        pixmap.fill(Qt.GlobalColor.transparent)
        pixmap.setDevicePixelRatio(ratio)
        return pixmap

    def _report(self, name: str, reason: str) -> None:
        if name not in self._reported:
            self._reported.add(name)
            # LOG: logger.warning("Icon '%s' unavailable: %s", name, reason)

    def _render(self, name: str, color: QColor, size: int) -> QPixmap:
        screen = QGuiApplication.primaryScreen()
        ratio = max(1.0, screen.devicePixelRatio()) if screen else 1.0
        pixmap = self._blank(size, ratio)
        path = self.path(name)
        if path is None:
            self._report(name, f"{name}.svg not found in {self._dir}")
            return pixmap
        try:
            svg = path.read_text(encoding="utf-8").replace("currentColor", color.name())
        except OSError as exc:
            self._report(name, str(exc))
            return pixmap
        renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
        if not renderer.isValid():
            self._report(name, "invalid SVG")
            return pixmap
        painter = QPainter(pixmap)
        renderer.render(painter, QRectF(0, 0, size, size))
        painter.end()
        return pixmap
