"""Qt-free layout math and keyboard display-order merge for the Console tab."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Sequence, Union

from organizer.models.voice_types import VoiceType
from organizer.ui.console_sizes import ButtonSize, size_spec

# Tiles are 3:2 rectangles (width:height), never smaller than 90x60.
MIN_TOGGLE_W = 90
MIN_TOGGLE_H = 60
MAX_TOGGLE_W = 150
# Indicator lamps never get smaller than this, so a toggle's minimum width
# grows with the number of Generals instead of clipping them.
MIN_INDICATOR = 12
INDICATOR_SPACING = 3
TOGGLE_MARGIN = 3
# R M A F C O switch tiles: fixed 30x30 squares with one letter, no lamps.
# Their row is wider than two minimum-width tiles: see ``GROUP_MIN_WIDTH``.
SWITCH_SIZE = 30
SWITCH_COUNT = 7  # R M A F C O and, set apart, Sostenuto
SOSTENUTO_GAP = 8
SWITCH_RESERVE_COLUMNS = 2
# A keyboard group's header ([<] name SLIDER [>]) needs at least this width.
HEADER_MIN_WIDTH = 182
# The R M A F C O S row (at the Console's 4 px gap) is wider than the header:
# no keyboard group is narrower than either.
GROUP_MIN_WIDTH = max(HEADER_MIN_WIDTH,
                      SWITCH_COUNT * SWITCH_SIZE + (SWITCH_COUNT - 1) * 4
                      + SOSTENUTO_GAP + 4)


def group_reserve_columns(size: ButtonSize, gap: int) -> int:
    """Tile columns every keyboard group reserves so its header and its R/M/A/F
    row fit: at least ``SWITCH_RESERVE_COLUMNS``, more for narrow tiles."""
    tile = size_spec(size).width
    needed = -(-(HEADER_MIN_WIDTH + gap) // (tile + gap))
    return max(SWITCH_RESERVE_COLUMNS, needed)


def indicator_min_width(general_count: int) -> int:
    """Width needed for Reed, Mixture, Crescendo and one lamp per General."""
    count = 3 + max(general_count, 0)
    return (
        2 * TOGGLE_MARGIN
        + count * MIN_INDICATOR
        + (count - 1) * INDICATOR_SPACING
    )


def min_toggle_width(
    general_count: int = 0, size: ButtonSize = ButtonSize.MEDIUM
) -> int:
    spec = size_spec(size)
    if spec.dot_lamps:  # Compact: lamps are dots, they never widen the tile
        return spec.width
    return max(spec.width, indicator_min_width(general_count))


def toggle_height(width: int, size: ButtonSize = ButtonSize.MEDIUM) -> int:
    """Tile height: 3:2 for Medium, square for Compact and Large."""
    if size is ButtonSize.MEDIUM:
        return round(width * 2 / 3)
    return width


MIN_DIGIT_SIDE = 20


def side_block_width(left: int, right: int) -> int:
    """Width of both side holders of the Combinations row: equal, so the
    number field between them sits at the centre of the whole row."""
    return max(left, right)


def digit_square_side(block_height: int, available_width: int, gap: int,
                      columns: int = 10) -> int:
    """Side of a Combinations digit square.

    Two rows of squares fill half of the right-hand block (``block_height``),
    but ``columns`` squares and their gaps must fit ``available_width``;
    never below ``MIN_DIGIT_SIDE``.
    """
    by_height = (block_height // 2 - gap) // 2
    by_width = (available_width - (columns - 1) * gap) // columns
    return max(MIN_DIGIT_SIDE, min(by_height, by_width))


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
    # Registers per row for each keyboard group (0 for an empty group); all
    # sub-groups of a keyboard share it.
    columns: tuple[int, ...] = field(default_factory=tuple)
    # Couplers per row in every block: as many as fit at ``toggle_w``, at
    # most the largest block (0 without couplers).
    coupler_columns: int = 0


Sizes = Union[int, Sequence[int]]


def sub_group_sizes(sizes: Sizes) -> tuple[int, ...]:
    """Non-empty sub-group sizes; a plain ``int`` is one sub-group."""
    if isinstance(sizes, int):
        items = (sizes,)
    else:
        items = tuple(sizes)
    return tuple(n for n in items if n > 0)


def stack_rows(sizes: Sizes, columns: int) -> int:
    """Tile rows of sub-groups stacked vertically, each wrapping at ``columns``."""
    if columns <= 0:
        return 0
    return sum(-(-n // columns) for n in sub_group_sizes(sizes))


def stack_height(sizes: Sizes, columns: int, h: int, gap: int,
                 section_gap: int) -> int:
    """Pixel height of stacked sub-groups: rows with ``gap`` between them and
    ``section_gap`` (instead of ``gap``) between two sub-groups."""
    parts = len(sub_group_sizes(sizes))
    rows = stack_rows(sizes, columns)
    if not rows:
        return 0
    return rows * h + (rows - parts) * gap + (parts - 1) * section_gap


def coupler_lines(groups: Sequence[int],
                  columns: int) -> tuple[list[list[int]], list[int]]:
    """Lines of whole groups of one coupler block, and the tile width of each
    group column.

    As many groups side by side as fit ``columns`` tiles, with every group
    column except the last holding groups of one size, so the lines align
    (four groups make two columns before they make one).
    """
    sizes = [n for n in groups if n > 0]
    for per_line in range(len(sizes), 1, -1):
        lines = [sizes[i:i + per_line] for i in range(0, len(sizes), per_line)]
        slots = [max(line[j] for line in lines if j < len(line))
                 for j in range(per_line)]
        aligned = all(line[j] == slots[j]
                      for line in lines for j in range(min(len(line), per_line - 1)))
        if aligned and sum(slots) <= columns:
            return lines, slots
    return [[n] for n in sizes], [min(max(sizes), columns)] if sizes else []


def coupler_cells(groups: Sequence[int], columns: int) -> list[tuple[int, int]]:
    """Grid cell of every toggle of one coupler block (unison, super, sub,
    bass/melody), laid out by ``coupler_lines``: a column is skipped between
    two group columns and a row between two lines. A group wider than
    ``columns`` wraps within its line."""
    columns = max(columns, 1)
    lines, slots = coupler_lines(groups, columns)
    cells: list[tuple[int, int]] = []
    row = 0
    for line in lines:
        for slot, size in enumerate(line):
            offset = sum(slots[:slot]) + slot
            cells.extend((row + index // columns, offset + index % columns)
                         for index in range(size))
        row = cells[-1][0] + 2
    return cells


def coupler_height(blocks: Sequence[Sizes], columns: int, h: int, gap: int,
                   section_gap: int) -> int:
    """Pixel height of the coupler blocks, stacked with ``section_gap``; a
    skipped row between two lines of a block adds one more ``gap``."""
    heights = []
    for block in blocks:
        groups = sub_group_sizes(block)
        if not groups or columns <= 0:
            continue
        lines, _slots = coupler_lines(groups, columns)
        # A line of several groups always fits one row.
        rows = sum(-(-max(line) // columns) for line in lines)
        heights.append(rows * h + (rows - 1) * gap + (len(lines) - 1) * gap)
    if not heights:
        return 0
    return sum(heights) + (len(heights) - 1) * section_gap


def distribute_columns(counts: list[Sizes], total: int,
                       minimum: int = 0) -> list[int]:
    """Split ``total`` columns across groups so the tallest group is shortest.

    A group is an ``int`` register count or a list of sub-group counts that
    share its columns (at most the largest sub-group's). Every non-empty
    group gets at least one column. ``minimum`` columns of width are
    reserved for every group (even an empty one), and a group uses its
    reserved columns before any spare one. Spare columns go to the group
    with the most rows until every group fits its sub-groups on one row each.
    """
    groups = [sub_group_sizes(n) for n in counts]
    widest = [max(g, default=0) for g in groups]
    columns = [min(n, max(1, minimum)) if n > 0 else 0 for n in widest]
    remaining = total - group_slots(columns, minimum)
    while remaining > 0:
        best = None
        for index, (sizes, n, c) in enumerate(zip(groups, widest, columns)):
            if c == 0 or c >= n:
                continue
            key = (stack_rows(sizes, c), sum(sizes))
            if best is None or key > best[0]:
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


def fit(width: int, height: int, group_voice_counts: list[Sizes],
        coupler_count: Sizes, fixed_height: int, gap: int,
        general_count: int = 0, group_gap: int | None = None,
        extra_rows: int = 0, min_group_columns: int = 0,
        section_gap: int | None = None,
        size: ButtonSize = ButtonSize.MEDIUM,
        min_group_width: int = 0) -> LayoutPlan:
    """Largest 3:2 toggle whose wrapped layout fits.

    Keyboards sit side by side; each fills the columns it is given before it
    wraps. A keyboard is an ``int`` register count or a list of sub-group
    counts (Fonds, Anches, Accessoires) stacked vertically, all wrapping at
    the keyboard's columns. Couplers (an ``int`` or a list of block sizes,
    one block per destination keyboard, each on its own rows) fill as many
    columns as fit at the tile width, at most the largest block.
    ``section_gap`` (default ``gap``) separates two stacked sub-groups or
    blocks instead of the row gap. ``extra_rows`` are further single rows
    of plan-sized tiles (none in the Console now: its 30px switch rows count
    in the fixed height), each counted with its gap. ``min_group_columns``
    tile widths are reserved for every group, empty ones included (the
    Console's row of four 30px switches heads each keyboard group). Never
    narrower than ``min_toggle_width`` (then ``scroll`` is True). Only
    Medium scales up (3:2); Compact and Large keep their preset size.
    """
    group_gap = gap * 3 if group_gap is None else group_gap
    section_gap = gap if section_gap is None else section_gap
    counts = [sub_group_sizes(n) for n in group_voice_counts]
    # A block is its size, or the sizes of its groups.
    if isinstance(coupler_count, int):
        coupler_count = [coupler_count]
    groups_of = [g for g in (sub_group_sizes(n) for n in coupler_count) if g]
    blocks = tuple(sum(g) for g in groups_of)
    # Room for the columns skipped between a block's groups.
    skipped = (max((len(g) for g in groups_of), default=1) - 1) * gap
    if min_group_columns > 0:
        groups = len(counts)
    else:
        groups = sum(1 for n in counts if n)
    min_w = min_toggle_width(general_count, size)
    max_w = MAX_TOGGLE_W if size_spec(size).scalable else min_w

    def per_row(w: int) -> int:
        return max((width + gap) // (w + gap), 0)

    def coupler_columns(w: int) -> int:
        if not blocks:
            return 0
        return max(1, min(max(blocks), (width - skipped + gap) // (w + gap)))

    def arrange(w: int) -> tuple[list[int], bool]:
        if not groups:
            return [0] * len(counts), True
        budget = (width - (groups - 1) * group_gap + groups * gap) // (w + gap)
        while True:
            columns = distribute_columns(counts, budget, min_group_columns)
            used = [max(c, min_group_columns) for c in columns]
            pixels = sum(
                max(c * (w + gap) - gap, min_group_width) for c in used if c
            ) + (groups - 1) * group_gap
            # A group widened to its minimum may take another's spare column.
            if not min_group_width or pixels <= width or budget <= 0:
                break
            if budget <= group_slots([1 if n else 0 for n in counts],
                                     min_group_columns):
                return columns, False
            budget -= 1
        return columns, budget >= group_slots(columns, min_group_columns)

    def height_fits(h: int, coup_cols: int, columns: list[int]) -> bool:
        coup_h = coupler_height(groups_of, coup_cols, h, gap, section_gap)
        voices_h = max(
            (stack_height(n, c, h, gap, section_gap)
             for n, c in zip(counts, columns)),
            default=0,
        )
        needed = coup_h + voices_h + (gap if coup_h and voices_h else 0)
        needed += extra_rows * (h + gap)
        return height - fixed_height >= needed

    def fits(w: int) -> tuple[bool, list[int], int]:
        coup_cols = coupler_columns(w)
        columns, width_ok = arrange(w)
        ok = (
            width_ok
            and (not blocks or per_row(w) >= 1)
            and height_fits(toggle_height(w, size), coup_cols, columns)
        )
        return ok, columns, coup_cols

    for w in range(max_w, min_w - 1, -1):
        ok, columns, coup_cols = fits(w)
        if ok:
            return LayoutPlan(
                w, toggle_height(w, size), False, tuple(columns), coup_cols
            )
    ok, columns, coup_cols = fits(min_w)
    return LayoutPlan(
        min_w, toggle_height(min_w, size), not ok, tuple(columns), coup_cols
    )


def merge_order(saved: list[str], keyboard_ids: list[str]) -> list[str]:
    """Saved display order minus unknown ids, then new ids in keyboard order."""
    known = set(keyboard_ids)
    result: list[str] = []
    for item in saved:
        if item in known and item not in result:
            result.append(item)
    result.extend(item for item in keyboard_ids if item not in result)
    return result
