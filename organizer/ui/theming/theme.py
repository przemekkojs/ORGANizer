"""Theme data model: loading and validation of ``colors/typography/metrics`` JSON."""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

REQUIRED_COLOR_ROLES = (
    "background",
    "surface",
    "surface_elevated",
    "text_primary",
    "text_secondary",
    "accent",
    "border",
    "error",
)
OPTIONAL_COLOR_ROLES = (
    "text_on_accent",
    "hover",
    "pressed",
    "focus",
    "disabled_text",
    "success",
    "warning",
    "info",
    "selection",
    "row_stripe",
    "toggle_on",
    "toggle_on_flute",
    "toggle_on_principal",
    "toggle_on_string",
    "toggle_on_mixture",
    "toggle_on_reed",
    "toggle_on_coupler_super",
    "toggle_on_coupler",
    "toggle_on_coupler_sub",
    "toggle_on_coupler_bass",
    "toggle_on_coupler_melody",
    "indicator_reed",
    "indicator_mixture",
    "indicator_crescendo",
    "indicator_general",
)
COLOR_ROLES = REQUIRED_COLOR_ROLES + OPTIONAL_COLOR_ROLES

TYPOGRAPHY_KEYS = (
    "family",
    "fallback_families",
    "size",
    "size_small",
    "size_title",
    "weight_regular",
    "weight_medium",
    "weight_semibold",
)
METRIC_KEYS = (
    "radius_small",
    "radius_button",
    "radius_input",
    "radius_panel",
    "radius_dialog",
    "spacing",
    "padding",
    "icon_size",
    "dialog_margin",
    "border_width",
    "title_bar_height",
)

_HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


class ThemeError(Exception):
    """A theme or stylesheet could not be loaded or is invalid."""


@dataclass(frozen=True)
class Theme:
    name: str
    colors: dict[str, str]
    typography: dict[str, Any]
    metrics: dict[str, int | float]


def list_themes(themes_dir: Path) -> list[str]:
    """Names of theme directories under ``themes_dir`` (sorted)."""
    try:
        return sorted(p.name for p in Path(themes_dir).iterdir() if p.is_dir())
    except OSError:
        return []


def _read_object(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ThemeError(f"Missing theme file: {path}") from None
    except (OSError, ValueError) as exc:
        raise ThemeError(f"Cannot read {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ThemeError(f"{path} must contain a JSON object")
    return data


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _validate_colors(values: dict[str, Any], source: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for key, value in values.items():
        if not isinstance(value, str) or not _HEX_COLOR.match(value):
            raise ThemeError(f"{source}: invalid color for '{key}': {value!r}")
        result[key] = value
    return result


def _validate_typography(values: dict[str, Any], source: str) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in values.items():
        if key == "family":
            if not isinstance(value, str) or not value.strip():
                raise ThemeError(f"{source}: 'family' must be a non-empty string")
        elif key == "fallback_families":
            if not isinstance(value, list) or not all(
                isinstance(item, str) and item.strip() for item in value
            ):
                raise ThemeError(f"{source}: 'fallback_families' must be a list of names")
        elif key.startswith("weight_"):
            if not isinstance(value, int) or isinstance(value, bool) or not 100 <= value <= 900:
                raise ThemeError(f"{source}: '{key}' must be an integer 100-900")
        else:
            if not _is_number(value) or value <= 0:
                raise ThemeError(f"{source}: '{key}' must be a positive number")
        result[key] = value
    return result


def _validate_metrics(values: dict[str, Any], source: str) -> dict[str, int | float]:
    result: dict[str, int | float] = {}
    for key, value in values.items():
        if not _is_number(value) or value < 0:
            raise ThemeError(f"{source}: '{key}' must be a non-negative number")
        result[key] = value
    return result


def _merge(
    own: dict[str, Any],
    keys: tuple[str, ...],
    baseline: dict[str, Any] | None,
    source: str,
) -> dict[str, Any]:
    unknown = sorted(set(own) - set(keys))
    if unknown:
        # LOG: logger.warning("%s: ignoring unknown keys %s", source, unknown)
        pass  # LOG: placeholder
    merged = {key: own[key] for key in keys if key in own}
    missing = [key for key in keys if key not in merged]
    if missing and baseline is None:
        raise ThemeError(f"{source}: missing keys {missing}")
    for key in missing:
        # LOG: logger.warning("%s: '%s' missing, using baseline value", source, key)
        merged[key] = baseline[key]  # type: ignore[index]
    return merged


def load_theme(themes_dir: Path, name: str, baseline: Theme | None = None) -> Theme:
    """Load ``themes_dir/<name>``.

    Malformed JSON, wrong types or invalid values raise :class:`ThemeError`.
    Missing keys are filled from ``baseline`` (with a warning); without a
    baseline every known key is required.
    """
    directory = Path(themes_dir) / name
    if not directory.is_dir():
        raise ThemeError(f"Unknown theme '{name}' ({directory} not found)")

    def part(file_name: str, keys, validate, base):
        source = f"{name}/{file_name}"
        if baseline is not None and not (directory / file_name).exists():
            # LOG: logger.warning("%s missing, using baseline", source)
            return dict(base)
        raw = _read_object(directory / file_name)
        validated = validate(raw, source)
        return validate(_merge(validated, keys, base, source), source)

    colors = part("colors.json", COLOR_ROLES, _validate_colors,
                  baseline.colors if baseline else None)
    typography = part("typography.json", TYPOGRAPHY_KEYS, _validate_typography,
                      baseline.typography if baseline else None)
    metrics = part("metrics.json", METRIC_KEYS, _validate_metrics,
                   baseline.metrics if baseline else None)
    return Theme(name=name, colors=colors, typography=typography, metrics=metrics)
