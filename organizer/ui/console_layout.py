"""Qt-free layout math and keyboard display-order merge for the Console tab."""

from __future__ import annotations

from dataclasses import dataclass

MIN_TOGGLE = 75
MAX_TOGGLE = 150
MAX_COUPLERS_PER_ROW = 10
MIN_COLUMN = 10
MAX_COLUMN = 15


def column_height(voice_count: int) -> int:
    """Rows per voice column (10-15) leaving the fewest empty slots in the last column."""
    if voice_count <= 0:
        return MIN_COLUMN
    best = MIN_COLUMN
    best_empty = None
    for h in range(MIN_COLUMN, MAX_COLUMN + 1):
        columns = -(-voice_count // h)
        empty = columns * h - voice_count
        if best_empty is None or empty <= best_empty:
            best, best_empty = h, empty
    return best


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


def group_columns(voice_count: int) -> int:
    return -(-voice_count // column_height(voice_count)) if voice_count > 0 else 0


def fit(width: int, height: int, group_voice_counts: list[int], coupler_count: int,
        fixed_height: int, gap: int) -> LayoutPlan:
    """Largest square toggle that fits; never below MIN_TOGGLE (then scroll=True)."""
    group_cols = [group_columns(n) for n in group_voice_counts]
    voice_cols = sum(group_cols)
    groups = sum(1 for c in group_cols if c)
    coup_cols = coupler_columns(coupler_count)
    cols = max(voice_cols, coup_cols)
    gaps_w = 0
    if voice_cols:
        gaps_w = max(gaps_w, (voice_cols - 1 + max(groups - 1, 0)) * gap)
    if coup_cols:
        gaps_w = max(gaps_w, (coup_cols - 1) * gap)
    tallest = max((min(n, column_height(n)) for n in group_voice_counts), default=0)
    rows = coupler_rows(coupler_count) + tallest
    sections = (1 if coupler_count else 0) + (1 if tallest else 0)
    gaps_h = max(rows - sections, 0) * gap + max(sections - 1, 0) * gap

    limits = []
    if cols:
        limits.append((width - gaps_w) // cols)
    if rows:
        limits.append((height - fixed_height - gaps_h) // rows)
    size = min(limits) if limits else MAX_TOGGLE
    size = min(size, MAX_TOGGLE)
    if size < MIN_TOGGLE:
        return LayoutPlan(MIN_TOGGLE, MIN_TOGGLE, scroll=bool(cols or rows))
    return LayoutPlan(size, size, scroll=False)


def merge_order(saved: list[str], keyboard_ids: list[str]) -> list[str]:
    """Saved display order minus unknown ids, then new ids in keyboard order."""
    known = set(keyboard_ids)
    result: list[str] = []
    for item in saved:
        if item in known and item not in result:
            result.append(item)
    result.extend(item for item in keyboard_ids if item not in result)
    return result
