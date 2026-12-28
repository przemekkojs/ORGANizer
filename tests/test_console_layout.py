from types import SimpleNamespace

from organizer.models.voice_types import VoiceType
import organizer.ui.console_layout as console_layout
from organizer.ui.console_layout import (
    MAX_TOGGLE_W,
    MIN_TOGGLE_H,
    MIN_TOGGLE_W,
    SWITCH_COUNT,
    SWITCH_RESERVE_COLUMNS,
    SWITCH_SIZE,
    console_voice_order,
    distribute_columns,
    fit,
    min_toggle_width,
    toggle_height,
)


def test_toggle_height_is_two_thirds_of_width():
    assert toggle_height(90) == 60
    assert toggle_height(150) == 100
    assert toggle_height(100) == 67
    assert MIN_TOGGLE_W == 90 and MIN_TOGGLE_H == 60 and MAX_TOGGLE_W == 150
    assert toggle_height(MIN_TOGGLE_W) == MIN_TOGGLE_H


def test_per_row_cap_is_gone():
    assert not hasattr(console_layout, "MAX_COUPLERS_PER_ROW")
    assert not hasattr(console_layout, "coupler_rows")
    assert not hasattr(console_layout, "coupler_columns")
    assert not hasattr(console_layout, "MIN_TOGGLE")


def test_min_width_still_grows_with_generals():
    assert min_toggle_width(0) == MIN_TOGGLE_W
    assert min_toggle_width(2) == MIN_TOGGLE_W
    assert min_toggle_width(3) > MIN_TOGGLE_W  # 6 lamps need 93 px
    assert min_toggle_width(10) > MIN_TOGGLE_W  # 13 lamps must not clip
    plan = fit(300, 200, [80] * 6, 10, 200, 4, general_count=10)
    assert plan.toggle_w == min_toggle_width(10)
    assert plan.toggle_h == toggle_height(plan.toggle_w)


def test_fit_never_below_90x60_and_scrolls():
    plan = fit(300, 200, [80] * 3, 10, 200, 4)
    assert (plan.toggle_w, plan.toggle_h) == (90, 60)
    assert plan.scroll is True


def test_fit_plan_height_matches_ratio():
    for width, height in ((2000, 4000), (1200, 900), (800, 700), (500, 3000)):
        plan = fit(width, height, [15, 12, 9], 12, 200, 4)
        assert plan.toggle_h == toggle_height(plan.toggle_w)
        assert MIN_TOGGLE_W <= plan.toggle_w <= MAX_TOGGLE_W


def test_couplers_have_no_per_row_cap():
    gap = 4
    width = 40 * (MAX_TOGGLE_W + gap) - gap  # exactly 40 tiles at max width
    plan = fit(width, 10000, [], 60, 0, gap)
    assert plan.toggle_w == MAX_TOGGLE_W
    assert plan.coupler_columns == 40
    plan = fit(10000, 10000, [], 60, 0, gap)
    assert plan.coupler_columns == 60


def test_couplers_wrap_into_the_height():
    # Couplers are counted in the height: a short window shrinks the tiles.
    tall = fit(1000, 4000, [], 30, 0, 4)
    short = fit(1000, 300, [], 30, 0, 4)
    assert short.toggle_w < tall.toggle_w
    rows = -(-30 // short.coupler_columns)
    assert rows * short.toggle_h + (rows - 1) * 4 <= 300
    assert not short.scroll


def test_fit_shrinks_to_fit_width():
    big = fit(2000, 1000, [15, 15, 15], 6, 200, 4)
    small = fit(800, 1000, [15, 15, 15], 6, 200, 4)
    assert small.toggle_w < big.toggle_w
    assert small.toggle_w >= MIN_TOGGLE_W
    assert not small.scroll


def test_fit_zero_groups_no_error():
    plan = fit(0, 0, [], 0, 0, 4)
    assert plan.toggle_w >= MIN_TOGGLE_W
    plan = fit(800, 600, [], 0, 100, 4)
    assert plan.toggle_w >= MIN_TOGGLE_W and not plan.scroll
    assert plan.coupler_columns == 0


def test_registers_fill_the_row_before_wrapping():
    # Three keyboards side by side: columns are shared out so the tallest
    # block is as short as possible, and a keyboard only wraps once full.
    plan = fit(1500, 4000, [8, 9, 7], 0, 0, 4)
    assert len(plan.columns) == 3
    assert all(c >= 1 for c in plan.columns)
    rows = max(-(-n // c) for n, c in zip([8, 9, 7], plan.columns))
    assert rows >= 1
    total_width = (
        sum(plan.columns) * (plan.toggle_w + 4) - 3 * 4 + 2 * 12
    )
    assert total_width <= 1500


def test_wide_window_puts_each_keyboard_on_one_row():
    plan = fit(3000, 4000, [4, 5, 4], 0, 0, 4)
    assert list(plan.columns) == [4, 5, 4]


def test_distribute_columns_gives_every_group_at_least_one():
    assert distribute_columns([5, 0, 3], 2) == [1, 0, 1]
    assert distribute_columns([5, 0, 3], 100) == [5, 0, 3]


def test_distribute_columns_favours_the_tallest_group():
    columns = distribute_columns([20, 4], 8)
    assert sum(columns) <= 8
    assert columns[0] > columns[1]


def _voice(name, kind):
    return SimpleNamespace(name=name, voice_type=kind)


def test_console_order_keeps_order_but_moves_reeds_to_the_end():
    voices = [
        _voice("Reed 8", VoiceType.REED),
        _voice("Principal 8", VoiceType.PRINCIPAL),
        _voice("Mixture", VoiceType.MIXTURE),
        _voice("Reed 4", VoiceType.REED),
        _voice("Flute 4", VoiceType.FLUTE),
    ]
    ordered = [v.name for v in console_voice_order(voices)]
    assert ordered == ["Principal 8", "Mixture", "Flute 4", "Reed 8", "Reed 4"]


def test_extra_rows_count_in_the_height():
    # Extra rows are further plan-sized tile rows (the Console's switch rows
    # are fixed 30px and count in the fixed height instead).
    plain = fit(1000, 350, [10], 0, 0, 4)
    extra = fit(1000, 350, [10], 0, 0, 4, extra_rows=2)
    assert plain.toggle_w == 150
    assert extra.toggle_w < plain.toggle_w and not extra.scroll
    rows = -(-10 // extra.columns[0]) + 2
    assert rows * extra.toggle_h + (rows - 1) * 4 <= 350


def _group_width(columns, minimum, w, gap):
    slots = max(columns, minimum)
    return slots * w + (slots - 1) * gap


def test_seven_switch_tiles_fit_the_group_minimum_width():
    from organizer.ui.console_layout import GROUP_MIN_WIDTH, HEADER_MIN_WIDTH

    # R M A F C O and S: seven 30x30 tiles at the Console's 4 px gap, S apart.
    assert (SWITCH_SIZE, SWITCH_COUNT, SWITCH_RESERVE_COLUMNS) == (30, 7, 2)
    row = SWITCH_COUNT * SWITCH_SIZE + (SWITCH_COUNT - 1) * 4 + 12
    assert GROUP_MIN_WIDTH == max(row, HEADER_MIN_WIDTH) == 246


def test_switch_row_reserves_two_columns_per_group():
    # Each keyboard group has a row of four 30px switches (R/M/A/F), so
    # a one-voice (or empty) group still needs two tile widths: the groups'
    # total width must stay within the window instead of overflowing.
    gap, group_gap, width = 4, 12, 700
    counts = [1, 0, 12]
    plan = fit(width, 4000, counts, 0, 0, gap, group_gap=group_gap,
               min_group_columns=2)
    total = sum(
        _group_width(c, 2, plan.toggle_w, gap) for c in plan.columns
    ) + (len(counts) - 1) * group_gap
    assert total <= width
    assert not plan.scroll
    assert plan.columns[0] == 1 and plan.columns[1] == 0


def test_canceler_minimum_makes_tiles_smaller_than_without():
    plain = fit(700, 4000, [1, 1, 1], 0, 0, 4, group_gap=12)
    reserved = fit(700, 4000, [1, 1, 1], 0, 0, 4, group_gap=12,
                   min_group_columns=2)
    assert reserved.toggle_w < plain.toggle_w


def test_distribute_columns_fills_reserved_columns_for_free():
    # Two reserved columns per group: a group may use both before any spare
    # column is spent on it.
    assert distribute_columns([5, 1, 0], 6, minimum=2) == [2, 1, 0]
    assert distribute_columns([5, 1, 0], 9, minimum=2) == [5, 1, 0]


# --- sub-groups (Fonds / Anches / Accessoires) and coupler blocks ----------

def _stack_height(sizes, columns, h, gap, section_gap):
    rows = [-(-n // columns) for n in sizes if n]
    total = sum(rows)
    return total * h + (total - len(rows)) * gap + (len(rows) - 1) * section_gap


def test_int_counts_equal_single_sub_group_and_single_block():
    for width, height in ((2000, 4000), (1200, 900), (800, 700), (500, 3000)):
        plain = fit(width, height, [15, 12, 9], 12, 200, 4)
        nested = fit(width, height, [[15], [12], [9]], [12], 200, 4)
        assert plain == nested


def test_sub_groups_share_the_keyboard_columns_capped_at_the_largest():
    plan = fit(3000, 4000, [[6, 4, 1], [2, 1]], 0, 0, 4)
    assert list(plan.columns) == [6, 2]


def test_sub_groups_stack_rows_and_section_gaps_in_the_height():
    gap, section_gap, height = 4, 20, 300
    sizes = [6, 4, 1]
    plan = fit(1000, height, [sizes], 0, 0, gap, section_gap=section_gap)
    assert not plan.scroll
    assert _stack_height(sizes, plan.columns[0], plan.toggle_h, gap,
                         section_gap) <= height
    # The same registers as one flat group would get bigger tiles.
    flat = fit(1000, height, [sum(sizes)], 0, 0, gap, section_gap=section_gap)
    assert flat.toggle_w > plan.toggle_w


def test_section_gap_costs_height():
    tight = fit(1000, 400, [[6, 6, 1]], 0, 0, 4, section_gap=4)
    loose = fit(1000, 400, [[6, 6, 1]], 0, 0, 4, section_gap=60)
    assert loose.toggle_w < tight.toggle_w


def test_empty_sub_groups_are_ignored():
    assert fit(1000, 600, [[5, 0, 1]], 0, 0, 4) == fit(1000, 600, [[5, 1]], 0, 0, 4)


def test_coupler_blocks_wrap_at_the_largest_block():
    plan = fit(10000, 10000, [], [8, 5, 8], 0, 4)
    assert plan.coupler_columns == 8


def test_coupler_blocks_stack_in_the_height():
    gap, section_gap, height = 4, 16, 400
    blocks = [7, 7, 7]
    plan = fit(1000, height, [], blocks, 0, gap, section_gap=section_gap)
    assert not plan.scroll
    assert _stack_height(blocks, plan.coupler_columns, plan.toggle_h, gap,
                         section_gap) <= height
    one_block = fit(1000, height, [], sum(blocks), 0, gap, section_gap=section_gap)
    assert one_block.toggle_w >= plan.toggle_w


def test_distribute_columns_with_sub_groups():
    assert distribute_columns([[6, 4, 1], [2]], 100) == [6, 2]
    assert distribute_columns([[4, 4], [6]], 6) == [4, 2]
    assert distribute_columns([[0], [3, 1]], 1) == [0, 1]
    assert distribute_columns([[1], [5]], 7, minimum=2) == [1, 5]


def test_compact_tile_is_45_square_and_ignores_generals():
    from organizer.ui.console_sizes import ButtonSize

    assert min_toggle_width(0, ButtonSize.COMPACT) == 45
    assert min_toggle_width(16, ButtonSize.COMPACT) == 45  # dot lamps
    assert toggle_height(45, ButtonSize.COMPACT) == 45


def test_large_is_90_square_and_lamps_still_widen_it():
    from organizer.ui.console_sizes import ButtonSize

    assert min_toggle_width(0, ButtonSize.LARGE) == 90
    assert toggle_height(90, ButtonSize.LARGE) == 90
    assert min_toggle_width(10, ButtonSize.LARGE) == min_toggle_width(10)
    assert toggle_height(120, ButtonSize.LARGE) == 120


def test_fit_fixed_sizes_do_not_scale_up():
    from organizer.ui.console_sizes import ButtonSize

    compact = fit(3000, 3000, [10, 10], 6, 100, 4, size=ButtonSize.COMPACT)
    assert (compact.toggle_w, compact.toggle_h, compact.scroll) == (45, 45, False)
    large = fit(3000, 3000, [10, 10], 6, 100, 4, size=ButtonSize.LARGE)
    assert (large.toggle_w, large.toggle_h, large.scroll) == (90, 90, False)


def test_fit_fixed_size_scrolls_when_it_does_not_fit():
    from organizer.ui.console_sizes import ButtonSize

    plan = fit(300, 200, [80] * 3, 10, 200, 4, size=ButtonSize.LARGE)
    assert (plan.toggle_w, plan.toggle_h) == (90, 90)
    assert plan.scroll is True


def test_medium_is_unchanged_by_default():
    from organizer.ui.console_sizes import ButtonSize

    default = fit(1200, 900, [15, 12, 9], 12, 200, 4)
    assert default == fit(1200, 900, [15, 12, 9], 12, 200, 4, size=ButtonSize.MEDIUM)


def test_group_reserve_columns_fit_the_header():
    from organizer.ui.console_layout import HEADER_MIN_WIDTH, group_reserve_columns
    from organizer.ui.console_sizes import ButtonSize, size_spec

    gap = 4
    for size in ButtonSize:
        columns = group_reserve_columns(size, gap)
        width = columns * size_spec(size).width + (columns - 1) * gap
        assert width >= HEADER_MIN_WIDTH
        assert columns >= SWITCH_RESERVE_COLUMNS
    assert group_reserve_columns(ButtonSize.MEDIUM, gap) == SWITCH_RESERVE_COLUMNS
    assert group_reserve_columns(ButtonSize.COMPACT, gap) == 4


def test_side_block_width_is_the_wider_side():
    from organizer.ui.console_layout import side_block_width
    assert side_block_width(300, 220) == 300
    assert side_block_width(100, 220) == 220
    assert side_block_width(0, 0) == 0


def test_fit_respects_min_group_width():
    from organizer.ui.console_layout import GROUP_MIN_WIDTH

    args = ([1, 1, 1, 1], [], 100, 4, 0, 12, 0, 2)
    narrow = 4 * 184 + 3 * 12
    assert not fit(narrow, 600, *args[:2], args[2], 4, 0, 12,
                   min_group_columns=2).scroll
    assert fit(narrow, 600, *args[:2], args[2], 4, 0, 12,
               min_group_columns=2, min_group_width=GROUP_MIN_WIDTH).scroll
    wide = 4 * 246 + 3 * 12
    plan = fit(wide, 600, *args[:2], args[2], 4, 0, 12,
               min_group_columns=2, min_group_width=GROUP_MIN_WIDTH)
    assert not plan.scroll
    assert 4 * max(2 * plan.toggle_w + 4, GROUP_MIN_WIDTH) + 36 <= wide


def test_coupler_cells():
    from organizer.ui.console_layout import coupler_cells

    assert coupler_cells([2, 1], 5) == [(0, 0), (0, 1), (0, 3)]
    assert coupler_cells([3, 1], 2) == [(0, 0), (0, 1), (1, 0), (3, 0)]


def test_coupler_cells_wrap_whole_groups_into_aligned_group_columns():
    from organizer.ui.console_layout import coupler_cells

    # 12 columns: unison|super over sub|bass-melody, one skipped column.
    cells = coupler_cells([3, 3, 3, 4], 12)
    assert [r for r, _c in cells] == [0] * 6 + [2] * 7
    assert [c for _r, c in cells] == [0, 1, 2, 4, 5, 6, 0, 1, 2, 4, 5, 6, 7]
    # Too narrow for two group columns: one group per line.
    assert {r for r, _c in coupler_cells([3, 3, 3, 4], 6)} == {0, 2, 4, 6}


def test_coupler_height_of_two_group_columns():
    from organizer.ui.console_layout import coupler_height

    assert coupler_height([[3, 3, 3, 4]], 12, 60, 4, 12) == 2 * 60 + 2 * 4


def test_coupler_height_counts_group_gaps():
    from organizer.ui.console_layout import coupler_height

    # One row: groups side by side. Wrapped: a skipped row between groups.
    assert coupler_height([[2, 1]], 3, 60, 4, 12) == 60
    assert coupler_height([[2, 1]], 2, 60, 4, 12) == 2 * 60 + 2 * 4
    assert coupler_height([[2], [1]], 2, 60, 4, 12) == 2 * 60 + 12
