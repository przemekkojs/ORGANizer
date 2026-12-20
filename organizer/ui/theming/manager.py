"""ThemeManager: the single owner of the active theme."""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

from PySide6.QtCore import QByteArray, QObject, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QImage, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication

from organizer.ui.theming.icons import IconProvider
from organizer.ui.theming.stylesheet import build_stylesheet, theme_mapping
from organizer.ui.theming.theme import Theme, ThemeError, list_themes, load_theme

logger = logging.getLogger(__name__)

PACKAGE_DIR = Path(__file__).resolve().parents[2]
DEFAULT_THEME = "graphite"

# Returned only when no theme at all could be loaded (even Graphite): a neutral
# sentinel so painters keep working. Real colors always come from theme files.
_NO_THEME_COLOR = QColor(128, 128, 128)


class ThemeManager(QObject):
    """Loads themes from JSON, builds the stylesheet and applies it to the app.

    Switching themes only swaps the application stylesheet/font and emits
    ``theme_changed``; no widget is recreated and no service is touched.
    """

    theme_changed = Signal(str)

    def __init__(
        self,
        themes_dir: Path | None = None,
        styles_dir: Path | None = None,
        icons_dir: Path | None = None,
        default: str = DEFAULT_THEME,
    ) -> None:
        super().__init__()
        self._themes_dir = Path(themes_dir) if themes_dir else PACKAGE_DIR / "themes"
        self._styles_dir = Path(styles_dir) if styles_dir else PACKAGE_DIR / "styles"
        self._icons = IconProvider(
            Path(icons_dir) if icons_dir else PACKAGE_DIR / "assets" / "icons"
        )
        self._icons_dir = self._icons._dir
        self._default = default
        self._app: QApplication | None = None
        self._theme: Theme | None = None
        self._stylesheet = ""
        self._baseline: Theme | None = None
        try:
            self._baseline = load_theme(self._themes_dir, default)
            self._activate(self._baseline)
        except ThemeError as exc:
            # LOG: logger.error("Default theme '%s' failed to load: %s", default, exc)
            pass  # LOG: placeholder

    # ---- state ------------------------------------------------------------
    @property
    def theme(self) -> Theme | None:
        return self._theme

    @property
    def theme_name(self) -> str:
        return self._theme.name if self._theme else ""

    def available_themes(self) -> list[str]:
        return list_themes(self._themes_dir)

    def stylesheet(self) -> str:
        return self._stylesheet

    # ---- lookups ----------------------------------------------------------
    def color(self, role: str) -> QColor:
        if self._theme is None or role not in self._theme.colors:
            if self._theme is not None:
                # LOG: logger.warning("Unknown color role '%s'", role)
                pass  # LOG: placeholder
            return QColor(_NO_THEME_COLOR)
        return QColor(self._theme.colors[role])

    def color_hex(self, role: str) -> str:
        return self.color(role).name()

    @property
    def typography(self) -> dict:
        return dict(self._theme.typography) if self._theme else {}

    @property
    def metrics(self) -> dict:
        return dict(self._theme.metrics) if self._theme else {}

    def metric(self, key: str, default: int | float = 0) -> int | float:
        return self._theme.metrics.get(key, default) if self._theme else default

    def arrow_down_path(self) -> Path:
        """PNG of the ``arrow-down`` chevron tinted with ``text_secondary``.

        QSS can only reference image files, so it is rendered once per theme
        colour into the temp folder (a QImage, which needs no QApplication).
        """
        color = self.color("text_secondary")
        folder = Path(tempfile.gettempdir()) / "organizer-theme-icons"
        target = folder / f"arrow-down-{color.name().lstrip('#')}.png"
        if target.is_file():
            return target
        source = self._icons.path("arrow-down")
        try:
            folder.mkdir(parents=True, exist_ok=True)
            svg = source.read_text(encoding="utf-8").replace("currentColor", color.name())
            renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
            image = QImage(48, 48, QImage.Format.Format_ARGB32)
            image.fill(Qt.GlobalColor.transparent)
            painter = QPainter(image)
            renderer.render(painter, QRectF(0, 0, 48, 48))
            painter.end()
            image.save(str(target), "PNG")
        except (OSError, AttributeError):
            pass  # LOG: placeholder; QSS then simply has no arrow image
        return target

    def icon_path(self, name: str) -> Path | None:
        return self._icons.path(name)

    def pixmap(self, name: str, role: str = "text_primary", size: int | None = None) -> QPixmap:
        return self._icons.pixmap(name, self.color(role), size or int(self.metric("icon_size", 18)))

    def icon(self, name: str, role: str = "text_primary", size: int | None = None) -> QIcon:
        return QIcon(self.pixmap(name, role, size))

    # ---- activation -------------------------------------------------------
    def set_theme(self, name: str) -> bool:
        """Switch to ``name``. On any failure fall back to the default theme.

        Returns True only when ``name`` itself became active.
        """
        try:
            theme = load_theme(self._themes_dir, name, baseline=self._baseline)
            self._activate(theme)
            ok = True
        except ThemeError as exc:
            # LOG: logger.error("Theme '%s' failed to load: %s", name, exc)
            ok = False
            try:
                if self._baseline is None:
                    raise ThemeError("no default theme available")
                self._activate(self._baseline)
            except ThemeError:
                self._theme = None
                self._stylesheet = ""
        self._apply_to_app()
        self.theme_changed.emit(self.theme_name)
        return ok

    def apply(self, app: QApplication) -> None:
        """Bind to ``app`` and apply the active theme (call before showing windows)."""
        self._app = app
        self._apply_to_app()
        _set_current(self)

    def _activate(self, theme: Theme) -> None:
        self._theme = theme
        stylesheet = build_stylesheet(
            self._styles_dir,
            theme_mapping(theme, arrow_down_url=self.arrow_down_path().as_posix()),
        )
        self._stylesheet = stylesheet
        self._icons.clear_cache()

    def _apply_to_app(self) -> None:
        app = self._app
        if app is None:
            return
        if self._theme is not None:
            app.setFont(self._build_font(self._theme))
            app.setPalette(self._build_palette(self._theme))
        app.setStyleSheet(self._stylesheet)

    @staticmethod
    def _build_palette(theme: Theme) -> QPalette:
        """Palette from semantic roles, so widgets the QSS does not reach (scroll
        area contents, custom paint) never fall back to the light system palette."""
        c = {role: QColor(value) for role, value in theme.colors.items()}
        palette = QPalette()
        R = QPalette.ColorRole
        for role, color in (
            (R.Window, c["background"]), (R.WindowText, c["text_primary"]),
            (R.Base, c["surface"]), (R.AlternateBase, c["background"]),
            (R.Text, c["text_primary"]), (R.Button, c["surface_elevated"]),
            (R.ButtonText, c["text_primary"]), (R.BrightText, c["text_primary"]),
            (R.ToolTipBase, c["surface_elevated"]), (R.ToolTipText, c["text_primary"]),
            (R.Highlight, c["selection"]), (R.HighlightedText, c["text_primary"]),
            (R.PlaceholderText, c["text_secondary"]), (R.Link, c["accent"]),
            (R.Mid, c["border"]), (R.Midlight, c["border"]), (R.Dark, c["border"]),
            (R.Light, c["surface_elevated"]), (R.Shadow, c["background"]),
        ):
            palette.setColor(role, color)
        for role in (R.WindowText, R.Text, R.ButtonText):
            palette.setColor(QPalette.ColorGroup.Disabled, role, c["disabled_text"])
        return palette

    @staticmethod
    def _build_font(theme: Theme) -> QFont:
        typo = theme.typography
        font = QFont()
        font.setFamilies([typo["family"], *typo.get("fallback_families", [])])
        font.setPointSizeF(float(typo["size"]))
        font.setWeight(QFont.Weight(int(typo["weight_regular"])))
        return font


_current: ThemeManager | None = None


def _set_current(manager: ThemeManager) -> None:
    global _current
    _current = manager


def current_theme_manager() -> ThemeManager:
    """The manager applied to the app (a default Graphite one if none yet).

    The one deliberate module-level accessor: custom-painted widgets and dialogs
    use it to read semantic colors without plumbing a manager through every
    constructor.
    """
    global _current
    if _current is None:
        _current = ThemeManager()
    return _current
