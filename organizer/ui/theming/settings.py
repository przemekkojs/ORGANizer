"""Persistence of UI preferences (theme name, register button size)."""

from __future__ import annotations

import json
import logging
from pathlib import Path

from organizer.ui.console_sizes import ButtonSize

logger = logging.getLogger(__name__)

DEFAULT_THEME = "graphite"


def default_settings_path() -> Path:
    """``ui-settings.json`` beside ``organizer.json`` (same config directory)."""
    return Path.home() / ".organizer" / "ui-settings.json"


class UiSettings:
    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path is not None else default_settings_path()
        self.theme = DEFAULT_THEME
        self.register_button_size = ButtonSize.MEDIUM
        self._load()

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError) as exc:
            # LOG: logger.warning("Cannot read %s: %s", self.path, exc)
            return
        if not isinstance(data, dict):
            return
        theme = data.get("theme")
        if isinstance(theme, str) and theme:
            self.theme = theme
        try:
            self.register_button_size = ButtonSize(data.get("register_button_size"))
        except ValueError:
            self.register_button_size = ButtonSize.MEDIUM

    def _save(self) -> None:
        payload = {
            "theme": self.theme,
            "register_button_size": self.register_button_size.value,
        }
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        except OSError as exc:
            # LOG: logger.warning("Cannot save %s: %s", self.path, exc)
            pass  # LOG: placeholder

    def save_theme(self, name: str) -> None:
        self.theme = name
        self._save()

    def save_register_button_size(self, size: ButtonSize) -> None:
        self.register_button_size = ButtonSize(size)
        self._save()
