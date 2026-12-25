"""QSS assembly: shared stylesheet files + ``{{placeholder}}`` substitution."""

from __future__ import annotations

import logging
import re
from pathlib import Path

from organizer.ui.theming.theme import Theme, ThemeError

logger = logging.getLogger(__name__)

# Component stylesheets appended after main.qss, in this order.
COMPONENT_ORDER = (
    "buttons",
    "inputs",
    "tabs",
    "tables",
    "sliders",
    "checkboxes",
    "scrollbars",
    "dialogs",
    "chrome",
    "console",
)

_PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z0-9_]+)\s*\}\}")


def _format_number(value: int | float) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)


def theme_mapping(theme: Theme, *, arrow_down_url: str = "") -> dict[str, str]:
    """Flat ``placeholder -> text`` mapping for a theme.

    ``arrow_down_url`` is the path of the rendered combo chevron; it is a file,
    so the manager supplies it (empty keeps this function file-free).
    """
    mapping: dict[str, str] = dict(theme.colors)
    # Optional roles the stylesheet names: a theme without them uses the accent.
    for role in ("toggle_on_coupler_bass", "toggle_on_coupler_melody"):
        mapping.setdefault(role, theme.colors["accent"])
    mapping["arrow_down_url"] = arrow_down_url
    families = [theme.typography["family"], *theme.typography.get("fallback_families", [])]
    mapping["font_family"] = ", ".join(
        f'"{name}"' if name != "sans-serif" else name for name in families
    )
    for key, value in theme.typography.items():
        if key in ("family", "fallback_families"):
            continue
        mapping[f"font_{key}"] = _format_number(value)
    for key, value in theme.metrics.items():
        mapping[key] = _format_number(value)
    return mapping


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ThemeError(f"Cannot read stylesheet {path}: {exc}") from exc


def build_stylesheet(styles_dir: Path, mapping: dict[str, str]) -> str:
    """Concatenate ``main.qss`` and the component files, substituting placeholders.

    A missing ``main.qss`` or an unknown placeholder raises :class:`ThemeError`;
    a missing component file is skipped with a warning.
    """
    styles_dir = Path(styles_dir)
    parts = [_read(styles_dir / "main.qss")]
    for name in COMPONENT_ORDER:
        path = styles_dir / "components" / f"{name}.qss"
        if not path.is_file():
            # LOG: logger.warning("Stylesheet component missing: %s", path)
            continue
        parts.append(_read(path))
    text = "\n".join(parts)

    def replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in mapping:
            raise ThemeError(f"Unknown stylesheet placeholder '{key}'")
        return mapping[key]

    return _PLACEHOLDER.sub(replace, text)
