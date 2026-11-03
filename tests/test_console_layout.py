from organizer.ui.console_layout import (
    MIN_TOGGLE, column_height, coupler_columns, fit,
)


def test_column_height_bounds():
    for n in range(0, 81):
        assert 10 <= column_height(n) <= 15


def test_column_height_minimizes_empty_slots():
    assert column_height(30) == 15
    assert column_height(20) == 10
    assert column_height(0) == 10


def test_coupler_columns_caps_at_10():
    assert coupler_columns(25) <= 10
    assert coupler_columns(14) == 7
    assert coupler_columns(0) == 0
    assert coupler_columns(3) == 3


def test_fit_shrinks_to_fit_width():
    big = fit(2000, 2000, [15, 15, 15], 6, 200, 4)
    small = fit(500, 2000, [15, 15, 15], 6, 200, 4)
    assert small.toggle_w < big.toggle_w
    assert small.toggle_w >= MIN_TOGGLE
    assert not small.scroll


def test_fit_never_below_min_and_sets_scroll():
    plan = fit(400, 800, [80] * 6, 10, 200, 4)
    assert plan.toggle_w == MIN_TOGGLE and plan.toggle_h == MIN_TOGGLE
    assert plan.scroll is True


def test_fit_zero_groups_no_error():
    plan = fit(0, 0, [], 0, 0, 4)
    assert plan.toggle_w >= MIN_TOGGLE
    plan = fit(800, 600, [], 0, 100, 4)
    assert plan.toggle_w >= MIN_TOGGLE and not plan.scroll
