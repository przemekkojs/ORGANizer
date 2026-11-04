"""Application-level helpers: install the saved theme, switch and persist."""

from __future__ import annotations

from PySide6.QtWidgets import QApplication

from organizer.ui.theming.manager import ThemeManager
from organizer.ui.theming.settings import UiSettings


def install_theme(app: QApplication, settings: UiSettings | None = None) -> ThemeManager:
    """Apply the saved theme (Graphite when unset/invalid). Call before any window."""
    settings = settings or UiSettings()
    manager = ThemeManager()
    manager.apply(app)
    if settings.theme != manager.theme_name:
        manager.set_theme(settings.theme)
    return manager


def switch_theme(manager: ThemeManager, settings: UiSettings, name: str) -> bool:
    """Switch at runtime; the choice is saved only when ``name`` really loaded."""
    ok = manager.set_theme(name)
    if ok:
        settings.save_theme(name)
    return ok
