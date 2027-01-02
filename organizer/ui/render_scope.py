"""Tracks which UI panels need re-rendering (pure logic, no Qt)."""

from __future__ import annotations

from enum import Enum, auto


class Panel(Enum):
    KEYBOARDS = auto()
    CONTROLLERS = auto()  # Swell and General Swell cards ("Swells" tab)
    CRESCENDO = auto()  # Crescendo card, config and stage matrix
    GENERALS = auto()
    VOICES = auto()
    COMBINATIONS = auto()
    PROFILES = auto()
    ENGINE = auto()  # sound engine settings/status ("Engine" tab)
    HARMONIZER = auto()


# Tab titles as constructed in MainWindow (``MainWindow._build_ui``); every
# tab except Console is owned by exactly one panel. Couplers live on the
# "Registers" tab, so they belong to VOICES.
PANEL_TAB_KEYS: dict[Panel, str] = {
    Panel.KEYBOARDS: "Keyboards",
    Panel.CONTROLLERS: "Swells",
    Panel.CRESCENDO: "Crescendo",
    Panel.GENERALS: "Generals",
    Panel.VOICES: "Registers",
    Panel.COMBINATIONS: "Combinations",
    Panel.PROFILES: "Instrument",
    Panel.ENGINE: "Engine",
    Panel.HARMONIZER: "Harmonizer",
}


class DirtyTracker:
    def __init__(self) -> None:
        self._dirty: set[Panel] = set()

    def mark(self, *panels: Panel) -> None:
        self._dirty.update(panels)

    def mark_all(self) -> None:
        self._dirty.update(Panel)

    def is_dirty(self, panel: Panel) -> bool:
        return panel in self._dirty

    def take_for_tab(self, tab_key: str) -> set[Panel]:
        taken = {
            panel
            for panel in self._dirty
            if PANEL_TAB_KEYS[panel] == tab_key
        }
        self._dirty -= taken
        return taken
