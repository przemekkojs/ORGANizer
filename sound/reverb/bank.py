"""The bank of reverbs the Engine tab offers (numpy-free)."""
from __future__ import annotations

from dataclasses import dataclass

from sound.reverb.spec import BUILTIN_SPECS

NONE_ID = "none"
BUILTIN_PREFIX = "builtin:"
LIBRARY_PREFIX = "library:"
KIND_BUILTIN = "builtin"
KIND_LIBRARY = "library"


@dataclass(frozen=True)
class ReverbEntry:
    id: str
    name: str
    kind: str


def builtin_entries() -> tuple[ReverbEntry, ...]:
    return tuple(
        ReverbEntry(f"{BUILTIN_PREFIX}{key}", key.capitalize(), KIND_BUILTIN)
        for key in BUILTIN_SPECS)
