"""Qt-free layout math and keyboard display-order merge for the Console tab."""

from __future__ import annotations

from dataclasses import dataclass, field

from organizer.models.voice_types import VoiceType

MIN_TOGGLE = 100
MAX_TOGGLE = 150
MAX_COUPLERS_PER_ROW = 10
# Indicator lamps never get smaller than this, so a toggle's minimum width
# grows with the number of Generals instead of clipping them.
MIN_INDICATOR = 12
INDICATOR_SPACING = 3
TOGGLE_MARGIN = 3


def indicator_min_width(general_count: int) -> int:
    """Width needed for Reed, Mixture, Crescendo and one lamp per General."""
    count = 3 + max(general_count, 0)
    return (
        2 * TOGGLE_MARGIN
        + count * MIN_INDICATOR
        + (count - 1) * INDICATOR_SPACING
    )


def min_toggle_width(general_count: int = 0) -> int:
    return max(MIN_TOGGLE, indicator_min_width(general_count))


def console_voice_order(voices: list) -> list:
    """Display order: the given (footage, type, name) order, reeds kept together last."""
    others = [v for v in voices if v.voice_type is not VoiceType.REED]
    reeds = [v for v in voices if v.voice_type is VoiceType.REED]
    return others + reeds


def coupler_rows(count: int) -> int:
    return -(-count // MAX_COUPLERS_PER_ROW) if count > 0 else 0


def coupler_columns(count: int) -> int:
    """Couplers per row (<= 10), balanced across rows."""
    rows = coupler_rows(count)
    return -(-count // rows) if rows else 0


@dataclass(frozen=True)
class LayoutPlan:
    toggle_w: int
    toggle_h: int
    scroll: bool
    # Registers per row for each keyboard group (0 for an empty group).
    columns: tuple[int, ...] = field(default_factory=tuple)


def distribute_columns(counts: list[int], total: int) -> list[int]:
    """Split ``total`` columns across groups so the tallest group is shortest.

    Every non-empty group gets at least one column. Spare columns go to the
    group with the most rows until every group fits on one row.
    """
    columns = [1 if n > 0 else 0 for n in counts]
    remaining = total - sum(columns)
    while remaining > 0:
        best = None
        for index, (n, c) in enumerate(zip(counts, columns)):
            if c == 0 or c >= n:
                continue
            key = (-(-n // c), n)
            if key[0] > 1 and (best is None or key > best[0]):
                best = (key, index)
        if best is None:
            break
        columns[best[1]] += 1
        remaining -= 1
    return columns


def _rows(counts: list[int], columns: list[int]) -> int:
    return max((-(-n // c) for n, c in zip(counts, columns) if c), default=0)


def fit(width: int, height: int, group_voice_counts: list[int], coupler_count: int,
        fixed_height: int, gap: int, general_count: int = 0,
        group_gap: int | None = None) -> LayoutPlan:
    """Largest square toggle whose wrapped layout fits.

    Keyboards sit side by side; each fills the columns it is given before it
    wraps. Never narrower than ``min_toggle_width`` (then ``scroll`` is True).
    """
    group_gap = gap * 3 if group_gap is None else group_gap
    counts = list(group_voice_counts)
    groups = sum(1 for n in counts if n > 0)
    coup_cols = coupler_columns(coupler_count)
    coup_rows = coupler_rows(coupler_count)
    min_w = min_toggle_width(general_count)

    def arrange(w: int) -> tuple[list[int], bool]:
        if not groups:
            return [0] * len(counts), True
        budget = (width - (groups - 1) * group_gap + groups * gap) // (w + gap)
        return distribute_columns(counts, budget), budget >= groups

    def height_fits(w: int, rows: int) -> bool:
        total_rows = coup_rows + rows
        sections = (1 if coupler_count else 0) + (1 if rows else 0)
        gaps_h = max(total_rows - sections, 0) * gap + max(sections - 1, 0) * gap
        return height - fixed_height - gaps_h >= total_rows * w

    for w in range(MAX_TOGGLE, min_w - 1, -1):
        if coup_cols and coup_cols * (w + gap) - gap > width:
            continue
        columns, width_ok = arrange(w)
        if width_ok and height_fits(w, _rows(counts, columns)):
            return LayoutPlan(w, w, False, tuple(columns))
    columns, _ = arrange(min_w)
    return LayoutPlan(min_w, min_w, bool(groups or coupler_count), tuple(columns))


def merge_order(saved: list[str], keyboard_ids: list[str]) -> list[str]:
    """Saved display order minus unknown ids, then new ids in keyboard order."""
    known = set(keyboard_ids)
    result: list[str] = []
    for item in saved:
        if item in known and item not in result:
            result.append(item)
    result.extend(item for item in keyboard_ids if item not in result)
    return result
