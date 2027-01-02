"""Persistence of UI preferences (theme, button size, sample library, RAM limit)."""

from __future__ import annotations

import json
import logging
from pathlib import Path

from organizer.ui.console_sizes import ButtonSize

logger = logging.getLogger(__name__)

DEFAULT_THEME = "graphite"
DEFAULT_MEMORY_LIMIT = 75
MIN_MEMORY_LIMIT = 10
MAX_MEMORY_LIMIT = 95


def default_settings_path() -> Path:
    """``ui-settings.json`` beside ``organizer.json`` (same config directory)."""
    return Path.home() / ".organizer" / "ui-settings.json"


def _second_console(data) -> dict:
    """The valid keys of a saved second-window record."""
    if not isinstance(data, dict):
        return {}
    result = {key: data[key] is True
              for key in ("open", "maximized", "fullscreen") if key in data}
    rect = data.get("geometry")
    if (isinstance(rect, list) and len(rect) == 4
            and all(type(v) is int and abs(v) < 100_000 for v in rect)
            and rect[2] > 0 and rect[3] > 0):
        result["geometry"] = list(rect)
    return result


class UiSettings:
    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path is not None else default_settings_path()
        self.theme = DEFAULT_THEME
        self.register_button_size = ButtonSize.MEDIUM
        self.memory_limit_percent = DEFAULT_MEMORY_LIMIT
        self.library_path: str | None = None
        self.import_source_root: str | None = None
        self.import_archive_dir: str | None = None
        # Hauptwerk/GrandOrgue ports; None until decided at the first start.
        self.use_external_host: bool | None = None
        self.wizard_offered = False
        self.facade_collapsed = False  # the drawing on the Keyboards tab
        # The second Console window: open, geometry, maximized, fullscreen.
        self.second_console: dict = {}
        self.virtual_keyboards_shown = False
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
        limit = data.get("memory_limit_percent")
        if type(limit) is int and MIN_MEMORY_LIMIT <= limit <= MAX_MEMORY_LIMIT:
            self.memory_limit_percent = limit
        library = data.get("library_path")
        if isinstance(library, str) and library:
            self.library_path = library
        source_root = data.get("import_source_root")
        if isinstance(source_root, str) and source_root:
            self.import_source_root = source_root
        archive_dir = data.get("import_archive_dir")
        if isinstance(archive_dir, str) and archive_dir:
            self.import_archive_dir = archive_dir
        external = data.get("use_external_host")
        if isinstance(external, bool):
            self.use_external_host = external
        self.wizard_offered = data.get("wizard_offered") is True
        self.facade_collapsed = data.get("facade_collapsed") is True
        self.second_console = _second_console(data.get("second_console"))
        self.virtual_keyboards_shown = data.get("virtual_keyboards_shown") is True
        try:
            self.register_button_size = ButtonSize(data.get("register_button_size"))
        except ValueError:
            self.register_button_size = ButtonSize.MEDIUM

    def _save(self) -> None:
        payload = {
            "theme": self.theme,
            "register_button_size": self.register_button_size.value,
            "memory_limit_percent": self.memory_limit_percent,
            "library_path": self.library_path,
            "import_source_root": self.import_source_root,
            "import_archive_dir": self.import_archive_dir,
            "use_external_host": self.use_external_host,
            "wizard_offered": self.wizard_offered,
            "second_console": self.second_console,
            "virtual_keyboards_shown": self.virtual_keyboards_shown,
            "facade_collapsed": self.facade_collapsed,
        }
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        except OSError as exc:
            # LOG: logger.warning("Cannot save %s: %s", self.path, exc)
            pass  # LOG: placeholder

    def save_import_source_root(self, path: str | None) -> None:
        self.import_source_root = path or None
        self._save()

    def save_import_archive_dir(self, path: str | None) -> None:
        self.import_archive_dir = path or None
        self._save()

    def save_external_host(self, enabled: bool) -> None:
        self.use_external_host = bool(enabled)
        self._save()

    def save_second_console(self, state: dict) -> None:
        self.second_console = _second_console(state)
        self._save()

    def save_virtual_keyboards_shown(self, shown: bool) -> None:
        self.virtual_keyboards_shown = bool(shown)
        self._save()

    def save_facade_collapsed(self, collapsed: bool) -> None:
        self.facade_collapsed = bool(collapsed)
        self._save()

    def save_wizard_offered(self) -> None:
        self.wizard_offered = True
        self._save()

    def save_theme(self, name: str) -> None:
        self.theme = name
        self._save()

    @property
    def library_directory(self) -> Path:
        """The chosen sample library folder, else ``library`` beside settings."""
        if self.library_path:
            return Path(self.library_path)
        return self.path.parent / "library"

    def save_sampler_preferences(self, limit: int, library: str | None) -> None:
        self.memory_limit_percent = max(
            MIN_MEMORY_LIMIT, min(MAX_MEMORY_LIMIT, int(limit)))
        self.library_path = library or None
        self._save()

    def save_register_button_size(self, size: ButtonSize) -> None:
        self.register_button_size = ButtonSize(size)
        self._save()
