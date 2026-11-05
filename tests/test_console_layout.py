from types import SimpleNamespace

from organizer.models.voice_types import VoiceType
from organizer.ui.console_layout import (
    MIN_TOGGLE,
    console_voice_order,
    coupler_columns,
    distribute_columns,
    fit,
    min_toggle_width,
)


def test_coupler_columns_caps_at_10():
    assert coupler_columns(25) <= 10
    assert coupler_columns(14) == 7
    assert coupler_columns(0) == 0
    assert coupler_columns(3) == 3


def test_min_toggle_width_is_100_and_grows_with_generals():
    assert MIN_TOGGLE == 100
    assert min_toggle_width(0) == 100
    assert min_toggle_width(3) == 100
    assert min_toggle_width(4) > 100
    assert min_toggle_width(10) > 100  # 13 lamps must not clip


def test_fit_shrinks_to_fit_width():
    big = fit(2000, 4000, [15, 15, 15], 6, 200, 4)
    small = fit(800, 4000, [15, 15, 15], 6, 200, 4)
    assert small.toggle_w < big.toggle_w
    assert small.toggle_w >= MIN_TOGGLE
    assert not small.scroll


def test_fit_never_below_min_and_sets_scroll():
    plan = fit(400, 800, [80] * 6, 10, 200, 4)
    assert plan.toggle_w == MIN_TOGGLE and plan.toggle_h == MIN_TOGGLE
    assert plan.scroll is True


def test_fit_min_width_includes_all_general_lamps():
    plan = fit(400, 800, [80] * 6, 10, 200, 4, general_count=10)
    assert plan.toggle_w == min_toggle_width(10) > MIN_TOGGLE


def test_fit_zero_groups_no_error():
    plan = fit(0, 0, [], 0, 0, 4)
    assert plan.toggle_w >= MIN_TOGGLE
    plan = fit(800, 600, [], 0, 100, 4)
    assert plan.toggle_w >= MIN_TOGGLE and not plan.scroll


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
