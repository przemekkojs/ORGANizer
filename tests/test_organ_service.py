from types import SimpleNamespace

from organizer.models import OrganState
from organizer.ui.main_window import MainWindow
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


def test_inverted_controllers_read_midi_and_persist_output_options(tmp_path):
    path = tmp_path / "organizer.json"
    service = OrganService(path)
    crescendo = service.add_controller("Crescendo", "Crescendo", "device-a", 11)
    service.update_controller(
        "Crescendo", crescendo.object_id, active=False, inverted=True
    )

    changed = service.update_from_midi("device-a", [0xB0, 11, 0])

    assert changed == [crescendo]
    assert crescendo.value == 127
    assert not crescendo.active
    assert crescendo.inverted
    restored = OrganService(path).state.crescendo
    assert restored is not None
    assert not restored.active
    assert restored.inverted
    assert restored.value == 127


def test_combinations_match_notes_instead_of_control_changes(tmp_path):
    path = tmp_path / "organizer.json"
    service = OrganService(path)
    combination = service.add_controller(
        "Combinations", "Combinations", "device-a", note=64
    )

    restored = OrganService(path).state.combinations
    assert restored is not None
    assert restored.note == 64
    assert "cc" not in service.state.to_dict()["combinations"]
    legacy = OrganState.from_dict(
        {
            "combinations": {
                "id": "legacy",
                "name": "Legacy",
                "device_id": "device-a",
                "cc": 65,
                "value": 0,
            }
        }
    )
    assert legacy.combinations is not None
    assert legacy.combinations.note == 65
    assert service.update_from_midi("device-a", [0xB0, 64, 127]) == []
    assert service.update_from_midi("device-a", [0x90, 64, 100]) == [
        combination
    ]
    assert service.update_from_midi("device-a", [0x80, 64, 0]) == [
        combination
    ]


def test_inactive_controller_does_not_send_and_inverted_output_is_reversed(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    crescendo = service.add_controller("Crescendo", "Crescendo", "device-a", 11)
    crescendo.inverted = True
    sent = []
    window = SimpleNamespace(
        organ_service=service,
        midi_service=SimpleNamespace(send_cc=lambda *message: sent.append(message)),
        _sync_controller_values=lambda _controllers: None,
    )

    MainWindow._set_controller_value(window, "Crescendo", crescendo, 127)
    assert sent == [("device-a", 11, 0)]

    crescendo.active = False
    MainWindow._set_controller_value(window, "Crescendo", crescendo, 40)
    assert crescendo.value == 40
    assert sent == [("device-a", 11, 0)]
