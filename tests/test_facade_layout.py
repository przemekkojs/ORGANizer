"""Where the facade sections stand (pure functions, no Qt)."""
from itertools import product

from organizer.ui.facade_layout import (
    FLOATING, PIPES, FacadeItem, balustrade_top, drop_position, layout_sections,
    lit_pipes, section_at)

W, H = 900.0, 320.0


def _one(lr="center", height="middle", depth="middle", name="k"):
    return FacadeItem(name, lr, height, depth)


def _section(item):
    return layout_sections([item], W, H)[0]


def test_left_right_and_height_place_the_section():
    left, right = _section(_one("left")), _section(_one("right"))
    assert left.x + left.w < W / 2 < right.x
    assert _section(_one(height="top")).y < _section(_one()).y
    assert _section(_one()).y < _section(_one(height="bottom")).y


def test_farther_is_smaller_and_positiv_stands_in_the_balustrade():
    near = _section(_one(depth="near"))
    far = _section(_one(depth="far"))
    assert far.w < near.w and far.h < near.h
    assert _section(_one("left", "top", "positiv")).y >= balustrade_top(H)


def test_keyboards_in_one_place_are_all_visible():
    for depths in product(("near", "far", "positiv"), repeat=3):
        items = [_one(depth=d, name=str(i)) for i, d in enumerate(depths)]
        sections = layout_sections(items, W, H)
        for section in sections:
            hit = section_at(sections, section.x + 1, section.y + section.h - 1)
            assert hit is section, depths


def test_sections_stay_inside_and_floating_is_on_top():
    items = [_one(lr, h, name=f"{lr}{h}") for lr in ("left", "center", "right")
             for h in ("bottom", "middle", "top")]
    sections = layout_sections(items, W, H, floating=True)
    assert sections[0].keyboard_id == FLOATING
    for s in sections:
        assert s.x >= 0 and s.y >= 0 and s.x + s.w <= W and s.y + s.h <= H
        if s.keyboard_id != FLOATING:
            assert s.y >= sections[0].y + sections[0].h


def test_empty_instrument():
    assert layout_sections([], W, H) == []
    assert section_at([], 1, 1) is None


def test_drop_position():
    assert drop_position(10, H * 0.2, W, H, "middle") == {
        "lr": "left", "height": "top"}
    assert drop_position(W - 10, balustrade_top(H) - 1, W, H, "far") == {
        "lr": "right", "height": "bottom"}
    assert drop_position(10, H - 2, W, H, "near") == {"depth": "positiv"}
    assert drop_position(W / 2, H * 0.4, W, H, "positiv") == {
        "lr": "center", "height": "middle", "depth": "middle"}


def test_pipes_flash_from_bass_to_treble_and_with_the_drawn_voices():
    assert lit_pipes([36], 36, 96, 1) == {0}
    assert lit_pipes([96], 36, 96, 1) == {PIPES - 1}
    assert lit_pipes([60], 36, 96, 0) == set()
    assert len(lit_pipes([60], 36, 96, 9)) > len(lit_pipes([60], 36, 96, 1))
    assert max(lit_pipes([96], 36, 96, 9)) == PIPES - 1
