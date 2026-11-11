from organizer.services.organ_service import OrganService
from organizer.ui.console_layout import merge_order


def test_merge_drops_unknown_and_appends_new():
    assert merge_order(["b", "x", "a"], ["a", "b", "c"]) == ["b", "a", "c"]
    assert merge_order([], ["a", "b"]) == ["a", "b"]


def _service(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    ids = [
        service.add_keyboard(name, "Manual", "dev").object_id
        for name in ("A", "B", "C")
    ]
    return service, ids


def test_move_swaps_neighbors_and_clamps(tmp_path):
    service, (a, b, c) = _service(tmp_path)
    service.move_console_keyboard(b, -1)
    assert service.console_keyboard_order() == [b, a, c]
    service.move_console_keyboard(b, -1)
    assert service.console_keyboard_order() == [b, a, c]
    service.move_console_keyboard(b, 5)
    assert service.console_keyboard_order() == [a, c, b]
    assert [k.object_id for k in service.state.keyboards] == [a, b, c]


def test_order_roundtrips_through_profile_store(tmp_path):
    service, (a, b, c) = _service(tmp_path)
    service.move_console_keyboard(c, -2)
    again = OrganService(tmp_path / "organizer.json")
    assert again.console_keyboard_order() == [c, a, b]


def test_profile_without_field_loads_and_not_emitted(tmp_path):
    service, _ = _service(tmp_path)
    assert "console_keyboard_order" not in service.state.to_dict()
    assert OrganService(tmp_path / "organizer.json").console_keyboard_order() == [
        k.object_id for k in service.state.keyboards
    ]


def test_order_survives_restart_with_active_profile(tmp_path):
    path = tmp_path / "organizer.json"
    service = OrganService(path)
    service.create_profile("P")
    a = service.add_keyboard("A", "Manual", "a").object_id
    b = service.add_keyboard("B", "Manual", "b").object_id
    c = service.add_keyboard("C", "Manual", "c").object_id
    service.move_console_keyboard(c, -2)
    assert service.console_keyboard_order() == [c, a, b]

    restored = OrganService(path)
    assert restored.console_keyboard_order() == [c, a, b]
