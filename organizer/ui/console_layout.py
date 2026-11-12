"""Qt-free layout math and keyboard display-order merge for the Console tab."""

from __future__ import annotations

from dataclasses import dataclass, field

from organizer.models.voice_types import VoiceType

# Tiles are 3:2 rectangles (width:height), never smaller than 90x60.
MIN_TOGGLE_W = 90
MIN_TOGGLE_H = 60
MAX_TOGGLE_W = 150
# Indicator lamps never get smaller than this, so a toggle's minimum width
# grows with the number of Generals instead of clipping them.
MIN_INDICATOR = 12
INDICATOR_SPACING = 3
TOGGLE_MARGIN = 3
# R, M, A, F switch tiles: fixed 30x30 squares with one letter, no lamps. Their
# row (4 * 30 + 3 gaps = 132 px at the 4 px gap) fits two minimum-width tiles
# (2 * 90 + gap = 184 px), so every keyboard group reserves that many columns.
SWITCH_SIZE = 30
SWITCH_COUNT = 4
SWITCH_RESERVE_COLUMNS = 2


def indicator_min_width(general_count: int) -> int:
    """Width needed for Reed, Mixture, Crescendo and one lamp per General."""
    count = 3 + max(general_count, 0)
    return (
        2 * TOGGLE_MARGIN
        + count * MIN_INDICATOR
        + (count - 1) * INDICATOR_SPACING
    )


def min_toggle_width(general_count: int = 0) -> int:
    return max(MIN_TOGGLE_W, indicator_min_width(general_count))


def toggle_height(width: int) -> int:
    """Height of a 3:2 tile of the given width."""
    return round(width * 2 / 3)


def console_voice_order(voices: list) -> list:
    """Display order: the given (footage, type, name) order, reeds kept together last."""
    others = [v for v in voices if v.voice_type is not VoiceType.REED]
    reeds = [v for v in voices if v.voice_type is VoiceType.REED]
    return others + reeds


@dataclass(frozen=True)
class LayoutPlan:
    toggle_w: int
    toggle_h: int
    scroll: bool
    # Registers per row for each keyboard group (0 for an empty group).
    columns: tuple[int, ...] = field(default_factory=tuple)
    # Couplers per row: as many as fit at ``toggle_w`` (0 without couplers).
    coupler_columns: int = 0


def distribute_columns(counts: list[int], total: int, minimum: int = 0) -> list[int]:
    """Split ``total`` columns across groups so the tallest group is shortest.

    Every non-empty group gets at least one column. ``minimum`` columns of
    width are reserved for every group (even an empty one), and a group uses
    its reserved columns before any spare one. Spare columns go to the group
    with the most rows until every group fits on one row.
    """
    columns = [min(n, max(1, minimum)) if n > 0 else 0 for n in counts]
    remaining = total - group_slots(columns, minimum)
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


def group_slots(columns: list[int], minimum: int = 0) -> int:
    """Tile widths the groups occupy: their columns, at least ``minimum``."""
    if minimum <= 0:
        return sum(columns)
    return sum(max(c, minimum) for c in columns)


def _rows(counts: list[int], columns: list[int]) -> int:
    return max((-(-n // c) for n, c in zip(counts, columns) if c), default=0)


def fit(width: int, height: int, group_voice_counts: list[int], coupler_count: int,
        fixed_height: int, gap: int, general_count: int = 0,
        group_gap: int | None = None, extra_rows: int = 0,
        min_group_columns: int = 0) -> LayoutPlan:
    """Largest 3:2 toggle whose wrapped layout fits.

    Keyboards sit side by side; each fills the columns it is given before it
    wraps. Couplers fill as many columns as fit at the tile width.
    ``extra_rows`` are further single rows of plan-sized tiles (none in
    the Console now: its 30px switch rows count in the fixed height), each
    counted with its gap. ``min_group_columns`` tile widths are reserved
    for every group, empty ones included (the Console's row of four 30px
    switches heads each keyboard group). Never narrower than
    ``min_toggle_width`` (then ``scroll`` is True).
    """
    group_gap = gap * 3 if group_gap is None else group_gap
    counts = list(group_voice_counts)
    if min_group_columns > 0:
        groups = len(counts)
    else:
        groups = sum(1 for n in counts if n > 0)
    min_w = min_toggle_width(general_count)

    def per_row(w: int) -> int:
        return max((width + gap) // (w + gap), 0)

    def couplers(w: int) -> tuple[int, int]:
        if not coupler_count:
            return 0, 0
        cols = max(1, min(coupler_count, per_row(w)))
        return cols, -(-coupler_count // cols)

    def arrange(w: int) -> tuple[list[int], bool]:
        if not groups:
            return [0] * len(counts), True
        budget = (width - (groups - 1) * group_gap + groups * gap) // (w + gap)
        columns = distribute_columns(counts, budget, min_group_columns)
        return columns, budget >= group_slots(columns, min_group_columns)

    def height_fits(h: int, coup_rows: int, rows: int) -> bool:
        total_rows = coup_rows + rows
        sections = (1 if coup_rows else 0) + (1 if rows else 0)
        gaps_h = max(total_rows - sections, 0) * gap + max(sections - 1, 0) * gap
        gaps_h += extra_rows * gap
        return height - fixed_height - gaps_h >= (total_rows + extra_rows) * h

    def fits(w: int) -> tuple[bool, list[int], int]:
        coup_cols, coup_rows = couplers(w)
        columns, width_ok = arrange(w)
        ok = (
            width_ok
            and (not coupler_count or per_row(w) >= 1)
            and height_fits(toggle_height(w), coup_rows, _rows(counts, columns))
        )
        return ok, columns, coup_cols

    for w in range(MAX_TOGGLE_W, min_w - 1, -1):
        ok, columns, coup_cols = fits(w)
        if ok:
            return LayoutPlan(w, toggle_height(w), False, tuple(columns), coup_cols)
    ok, columns, coup_cols = fits(min_w)
    return LayoutPlan(min_w, toggle_height(min_w), not ok, tuple(columns), coup_cols)


def merge_order(saved: list[str], keyboard_ids: list[str]) -> list[str]:
    """Saved display order minus unknown ids, then new ids in keyboard order."""
    known = set(keyboard_ids)
    result: list[str] = []
    for item in saved:
        if item in known and item not in result:
            result.append(item)
    result.extend(item for item in keyboard_ids if item not in result)
    return result
