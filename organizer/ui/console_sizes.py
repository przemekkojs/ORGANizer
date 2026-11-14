"""Qt-free register button size presets for the Console."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Callable


class ButtonSize(str, Enum):
    COMPACT = "compact"
    MEDIUM = "medium"
    LARGE = "large"


@dataclass(frozen=True)
class SizeSpec:
    width: int
    height: int
    # Medium grows with the window (3:2, up to ``MAX_TOGGLE_W``); the others
    # keep exactly this size.
    scalable: bool
    # Indicator lamps are small dots over the label instead of a row.
    dot_lamps: bool


_SPECS = {
    ButtonSize.COMPACT: SizeSpec(45, 45, False, True),
    ButtonSize.MEDIUM: SizeSpec(90, 60, True, False),
    ButtonSize.LARGE: SizeSpec(90, 90, False, False),
}


def size_spec(size: ButtonSize) -> SizeSpec:
    return _SPECS[size]


def largest_font_px(
    fits: Callable[[int], bool], low: int = 6, high: int = 24
) -> int:
    """Largest pixel size in ``[low, high]`` for which ``fits`` holds.

    ``fits`` must be monotonic (true up to some size). ``low`` when nothing fits.
    """
    best = low
    lo, hi = low, high
    while lo <= hi:
        mid = (lo + hi) // 2
        if fits(mid):
            best = mid
            lo = mid + 1
        else:
            hi = mid - 1
    return best
