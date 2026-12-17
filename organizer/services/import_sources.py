"""Finding an installed Hauptwerk sample set folder (Qt-free)."""
from __future__ import annotations

import os
import string
from collections.abc import Iterable
from pathlib import Path

HAUPTWERK_ROOT_ENV = "ORGANIZER_HAUPTWERK_ROOT"
_CHILD = "HauptwerkSampleSetsAndComponents"
_DRIVE_LOCATIONS = (
    ("Hauptwerk Virtual Pipe Organ", _CHILD),
    ("Program Files", "Hauptwerk", "Samplesets", _CHILD),
    ("Hauptwerk", _CHILD),
)


def is_hauptwerk_root(path: Path) -> bool:
    try:
        return (Path(path) / "OrganDefinitions").is_dir()
    except OSError:
        return False


def normalize_root(path: Path) -> Path | None:
    """The folder itself, or its HauptwerkSampleSetsAndComponents child."""
    path = Path(path)
    if is_hauptwerk_root(path):
        return path
    child = path / _CHILD
    return child if is_hauptwerk_root(child) else None


def _default_drives() -> list[str]:
    if hasattr(os, "listdrives"):
        return list(os.listdrives())
    return [f"{d}:\\" for d in string.ascii_uppercase if Path(f"{d}:\\").exists()]


def candidate_roots(remembered: str | None,
                    drives: Iterable[str] | None = None) -> list[Path]:
    """The remembered folder, the environment variable, then the usual locations."""
    guesses: list[Path] = []
    if remembered:
        guesses.append(Path(remembered))
    env = os.environ.get(HAUPTWERK_ROOT_ENV)
    if env:
        guesses.append(Path(env))
    for drive in (_default_drives() if drives is None else drives):
        for parts in _DRIVE_LOCATIONS:
            guesses.append(Path(drive).joinpath(*parts))
    found: list[Path] = []
    seen: set[str] = set()
    for guess in guesses:
        root = normalize_root(guess)
        if root is None:
            continue
        key = os.path.normcase(str(root))
        if key not in seen:
            seen.add(key)
            found.append(root)
    return found
