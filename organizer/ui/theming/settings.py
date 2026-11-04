"""Persistence of UI preferences (currently the theme name)."""

from __future__ import annotations

import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

DEFAULT_THEME = "graphite"


def default_settings_path() -> Path:
    """``ui-settings.json`` beside ``organizer.json`` (same config directory)."""
    return Path.home() / ".organizer" / "ui-settings.json"


class UiSettings:
    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path is not None else default_settings_path()
        self.theme = self._load_theme()

    def _load_theme(self) -> str:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return DEFAULT_THEME
        except (OSError, ValueError) as exc:
            logger.warning("Cannot read %s: %s", self.path, exc)
            return DEFAULT_THEME
        theme = data.get("theme") if isinstance(data, dict) else None
        return theme if isinstance(theme, str) and theme else DEFAULT_THEME

    def save_theme(self, name: str) -> None:
        self.theme = name
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps({"theme": name}, indent=2), encoding="utf-8")
        except OSError as exc:
            logger.warning("Cannot save %s: %s", self.path, exc)
