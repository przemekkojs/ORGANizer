"""Manual hierarchy: which manual is above which (pyramid coupling)."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import QComboBox  # noqa: E402

from organizer.models import OrganState, manual_order  # noqa: E402
from organizer.services.organ_service import OrganService  # noqa: E402
from tests.test_console_tab import close, make_window  # noqa: E402


def _organ(tmp_path):
    organ = OrganService(tmp_path / "o.json")
    a = organ.add_keyboard("A", "Manual", "d")
    pedal = organ.add_keyboard("P", "Pedal", "d2")
    b = organ.add_keyboard("B", "Manual", "d3")
    return organ, a, pedal, b


def test_order_defaults_to_creation(tmp_path):
    organ, a, _pedal, b = _organ(tmp_path)
    assert manual_order(organ.state.keyboards) == [a, b]


def test_choosing_a_taken_number_swaps_and_persists(tmp_path):
    organ, a, _pedal, b = _organ(tmp_path)
    organ.set_manual_rank(a.object_id, 2)
    assert manual_order(organ.state.keyboards) == [b, a]
    assert (a.manual_rank, b.manual_rank) == (2, 1)
    reloaded = OrganService(tmp_path / "o.json")
    assert [k.manual_rank for k in reloaded.state.keyboards] == [2, None, 1]


def test_pedal_has_no_rank_and_the_range_is_the_manuals(tmp_path):
    organ, a, pedal, _b = _organ(tmp_path)
    for keyboard_id, rank in ((pedal.object_id, 1), (a.object_id, 0),
                              (a.object_id, 3)):
        with pytest.raises(ValueError):
            organ.set_manual_rank(keyboard_id, rank)


def test_removing_a_manual_closes_the_gap_and_a_new_one_goes_on_top(tmp_path):
    organ, a, _pedal, b = _organ(tmp_path)
    c = organ.add_keyboard("C", "Manual", "d4")
    organ.set_manual_rank(c.object_id, 1)
    organ.remove_keyboard(a.object_id)
    d = organ.add_keyboard("D", "Manual", "d5")
    assert manual_order(organ.state.keyboards) == [c, b, d]
    organ.set_manual_rank(d.object_id, 1)
    assert [k.manual_rank for k in manual_order(organ.state.keyboards)] == [1, 2, 3]


@pytest.mark.parametrize("value", [0, -1, "2", True, 1.5, None])
def test_hand_edited_rank_loads_as_unset(tmp_path, value):
    organ, a, _pedal, _b = _organ(tmp_path)
    data = organ.state.to_dict()
    data["keyboards"][0]["manual_rank"] = value
    assert OrganState.from_dict(data).keyboards[0].manual_rank is None


def test_keyboard_cards_offer_the_hierarchy(tmp_path):
    def populate(organ):
        organ.add_keyboard("A", "Manual", "d")
        organ.add_keyboard("P", "Pedal", "d2")
        organ.add_keyboard("B", "Manual", "d3")

    window, organ, midi = make_window(tmp_path, populate)
    try:
        window.tab_widget.setCurrentIndex(1)

        def combos():
            return [c for c in window.findChildren(QComboBox, "keyboard-manual-rank")]

        first, second = combos()[-2:]
        assert len(combos()) == 2
        assert [first.itemText(i) for i in range(first.count())] == ["I", "II"]
        assert (first.currentText(), second.currentText()) == ("I", "II")
        first.setCurrentIndex(1)
        a, _pedal, b = organ.state.keyboards
        assert manual_order(organ.state.keyboards) == [b, a]
    finally:
        close(window, midi)
