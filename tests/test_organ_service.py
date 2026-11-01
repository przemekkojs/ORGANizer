from organizer.services.organ_service import OrganService


def test_keyboard_add_remove_generates_and_preserves_only_relevant_couplers(
    tmp_path,
):
    service = OrganService(tmp_path / "organizer.json")
    manual = service.add_keyboard("Great", "Manual", "great-device")
    self_super = next(
        item
        for item in service.state.couplers
        if item.source_id == manual.object_id
        and item.destination_id == manual.object_id
        and item.octave_shift == 12
    )
    service.set_coupler(
        manual.object_id, manual.object_id, 12, True
    )
    pedal = service.add_keyboard("Pedal", "Pedal", "pedal-device")
    service.add_keyboard("Swell", "Manual", "swell-device")

    assert len(service.state.couplers) == 27
    assert next(
        item for item in service.state.couplers if item.key == self_super.key
    ).enabled
    service.remove_keyboard(pedal.object_id)

    assert len(service.state.keyboards) == 2
    assert len(service.state.couplers) == 12
    assert all(
        item.source_id != pedal.object_id
        and item.destination_id != pedal.object_id
        for item in service.state.couplers
    )
    assert next(
        item for item in service.state.couplers if item.key == self_super.key
    ).enabled


def test_singleton_controllers_and_general_swell_state_persist(tmp_path):
    path = tmp_path / "organizer.json"
    service = OrganService(path)
    service.add_controller("Crescendo", "Crescendo", "device-a", 11)
    swell = service.add_controller("Swell", "Swell 1", "device-b", 7)
    general = service.add_general_swell("General", "device-c")
    service.assign_general_swell(general.object_id, swell.object_id, True)
    service.set_value("General Swell", general.object_id, 80)

    restored = OrganService(path)

    assert restored.state.crescendo is not None
    assert restored.state.swells[0].value == 80
    assert restored.state.general_swells[0].swell_ids == [swell.object_id]
    assert restored.state.general_swells[0].value == 80


def test_only_one_pedal_keyboard_can_be_added(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    service.add_keyboard("Pedal", "Pedal", "pedal")

    try:
        service.add_keyboard("Second Pedal", "Pedal", "other")
    except ValueError as exc:
        assert "Only one Pedal" in str(exc)
    else:
        raise AssertionError("Expected the second Pedal keyboard to be rejected")


def test_general_swell_stays_in_sync_with_assigned_swells(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    swell = service.add_controller("Swell", "Swell 1", "device-b", 7)
    general = service.add_general_swell("General", "device-c")
    service.assign_general_swell(general.object_id, swell.object_id, True)

    service.set_value("Swell", swell.object_id, 80)
    assert general.value == 80

    service.set_value("General Swell", general.object_id, 42)
    assert swell.value == 42

    changed = service.update_from_midi("device-b", [0xB0, 7, 99])
    assert {item.object_id for item in changed} == {swell.object_id, general.object_id}
    assert swell.value == 99
    assert general.value == 99
