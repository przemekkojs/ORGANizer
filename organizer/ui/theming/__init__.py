"""Theming: JSON themes, shared QSS, tinted SVG icons, runtime switching."""

from organizer.ui.theming.icons import IconProvider
from organizer.ui.theming.manager import ThemeManager, current_theme_manager
from organizer.ui.theming.settings import UiSettings
from organizer.ui.theming.theme import Theme, ThemeError

__all__ = [
    "IconProvider",
    "Theme",
    "ThemeError",
    "ThemeManager",
    "UiSettings",
    "current_theme_manager",
]
