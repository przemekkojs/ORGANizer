from organizer.models import Coupler
from organizer.ui.coupler_order import ordered_coupler_groups


def _all(ids):
    return [
        Coupler(s, d, shift)
        for d in ids
        for s in ids
        for shift in (0, 12, -12)
    ]


def _keys(group):
    return [(c.source_id, c.octave_shift) for c in group]


def test_groups_per_destination_unison_super_sub():
    groups = ordered_coupler_groups(_all(["I", "II", "P"]), ["I", "II", "P"])
    assert [g[0].destination_id for g in groups] == ["I", "II", "P"]
    assert _keys(groups[0]) == [
        ("I", 0), ("II", 0), ("P", 0),
        ("I", 12), ("II", 12), ("P", 12),
        ("I", -12), ("II", -12), ("P", -12),
    ]


def test_console_order_reorders_groups_and_sources():
    groups = ordered_coupler_groups(_all(["I", "II", "P"]), ["P", "I", "II"])
    assert [g[0].destination_id for g in groups] == ["P", "I", "II"]
    assert _keys(groups[1])[:3] == [("P", 0), ("I", 0), ("II", 0)]


def test_keyboards_missing_from_order_are_appended_in_state_order():
    groups = ordered_coupler_groups(_all(["I", "II", "P"]), ["II"])
    assert [g[0].destination_id for g in groups] == ["II", "I", "P"]
    assert _keys(groups[0])[:3] == [("II", 0), ("I", 0), ("P", 0)]
