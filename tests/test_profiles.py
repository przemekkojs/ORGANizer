import json
from types import SimpleNamespace

import pytest

from organizer.services.organ_service import OrganService
from organizer.services.profile_store import ProfileStorageError


def test_profiles_keep_instrument_combinations_and_crescendo_independent(tmp_path):
    config_path = tmp_path / "organizer.json"
    service = OrganService(config_path)
    keyboard = service.add_keyboard("Great", "Manual", "great")
    voice = service.add_voice(keyboard.object_id, "Principal")
    stage = service.add_crescendo_stage()

    hauptwerk_id = service.create_profile("Hauptwerk")
    default_combination_id = service.active_combination_id
    service.set_voice_enabled(voice.voice_id, True)
    service.save_combination(4)
    service.set_crescendo_route(stage.stage_id, "voice", voice.voice_id, True)
    main_crescendo_id = service.create_crescendo_config("Main Crescendo")
    service.save_crescendo_config()
    service.save_profile()

    service.rename_keyboard(keyboard.object_id, "Positive")
    service.set_voice_enabled(voice.voice_id, False)
    service.set_crescendo_route(stage.stage_id, "voice", voice.voice_id, False)
    positive_id = service.create_profile("Positive")
    quiet_combination_id = service.create_combination_config("Quiet")
    service.save_combination(8)
    service.save_combination_config()

    service.load_profile(hauptwerk_id)

    assert service.state.keyboards[0].name == "Great"
    assert service.active_combination_id == default_combination_id
    assert service.combination_states(4).voice_states[voice.voice_id] is True
    assert service.combination_states(8).voice_states[voice.voice_id] is False
    assert service.active_crescendo_id == main_crescendo_id
    assert service.state.crescendo_stages[0].voice_actions[voice.voice_id] is True

    service.load_profile(positive_id)
    assert service.state.keyboards[0].name == "Positive"
    assert service.active_combination_id == quiet_combination_id
    assert service.combination_states(4).voice_states[voice.voice_id] is True
    assert service.combination_states(8).voice_states[voice.voice_id] is False
    assert service.state.crescendo_stages[0].voice_actions[voice.voice_id] is False
    assert {
        config["name"] for config in service.crescendo_configurations
    } == {"Default", "Main Crescendo"}
    assert {
        config["name"] for config in service.combination_configurations
    } == {"Default", "Quiet"}

    stored = service.profile_store.load_profile(positive_id)
    assert len(stored["combination_configs"]) == 2
    assert all(
        len(config["slots"]) == 10_000
        and config["slots"][9_999]["number"] == 9_999
        for config in stored["combination_configs"]
    )

    restored = OrganService(config_path)
    assert restored.active_profile_id == positive_id
    assert restored.active_profile_name == "Positive"
    assert restored.active_combination_id == quiet_combination_id

    service.load_profile(hauptwerk_id)
    default_id = next(
        config["config_id"]
        for config in service.crescendo_configurations
        if config["name"] == "Default"
    )
    service.load_crescendo_config(default_id)
    restored = OrganService(config_path)
    assert restored.active_profile_id == hauptwerk_id
    assert restored.active_crescendo_id == default_id


def test_combination_sets_save_switch_rename_and_delete_independently(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    keyboard = service.add_keyboard("Great", "Manual", "great")
    voice = service.add_voice(keyboard.object_id, "Principal")
    service.create_profile("Hauptwerk")
    first_id = service.active_combination_id
    assert first_id is not None

    service.set_voice_enabled(voice.voice_id, True)
    service.save_combination(9999)
    second_id = service.create_combination_config("Festival")
    service.save_combination(8)
    service.save_combination_config()

    service.load_combination_config(first_id)
    assert service.combination_states(9999).voice_states[voice.voice_id] is True
    assert service.combination_states(8).voice_states[voice.voice_id] is False

    service.load_combination_config(second_id)
    assert service.combination_states(9999).voice_states[voice.voice_id] is True
    assert service.combination_states(8).voice_states[voice.voice_id] is True
    service.rename_combination_config(second_id, "Festival Organ")
    assert {
        config["name"] for config in service.combination_configurations
    } == {"Default", "Festival Organ"}

    service.delete_combination_config(second_id)
    assert service.active_combination_id == first_id
    assert [config["name"] for config in service.combination_configurations] == [
        "Default"
    ]
    with pytest.raises(ValueError, match="at least one"):
        service.delete_combination_config(first_id)

    restored = OrganService(tmp_path / "organizer.json")
    assert restored.active_combination_id == first_id
    assert len(restored.profile_store.load_profile(service.active_profile_id)[
        "combination_configs"
    ]) == 1


def test_saving_a_combination_does_not_save_profile_instrument_changes(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    keyboard = service.add_keyboard("Great", "Manual", "great")
    profile_id = service.create_profile("Hauptwerk")

    service.rename_keyboard(keyboard.object_id, "Unsaved keyboard name")
    service.save_combination(12)
    service.load_profile(profile_id)

    assert service.state.keyboards[0].name == "Great"

    service.rename_keyboard(keyboard.object_id, "Saved keyboard name")
    service.save_profile()
    service.load_profile(profile_id)
    assert service.state.keyboards[0].name == "Saved keyboard name"


def test_empty_profile_starts_blank_and_preserves_existing_profiles(tmp_path):
    config_path = tmp_path / "organizer.json"
    service = OrganService(config_path)
    keyboard = service.add_keyboard("Great", "Manual", "great")
    voice = service.add_voice(keyboard.object_id, "Principal")
    existing_profile_id = service.create_profile("Hauptwerk")
    service.save_profile()

    empty_profile_id = service.create_empty_profile("Empty Organ")

    assert service.active_profile_id == empty_profile_id
    assert service.active_profile_name == "Empty Organ"
    assert service.state.keyboards == []
    assert service.state.voices == {}
    assert service.state.couplers == []
    assert service.state.combination_presets == {}
    assert service.combination_configurations[0]["name"] == "Default"
    assert service.crescendo_configurations[0]["name"] == "Default"
    assert service.crescendo_configurations[0]["config_id"] == (
        service.active_crescendo_id
    )
    assert {
        profile["profile_id"] for profile in service.list_profiles()
    } == {existing_profile_id, empty_profile_id}

    service.load_profile(existing_profile_id)
    assert service.state.keyboards[0].name == "Great"
    assert service.state.voices[voice.voice_id].name == "Principal"

    restored = OrganService(config_path)
    assert restored.active_profile_id == existing_profile_id

    restored.load_profile(empty_profile_id)
    assert restored.state.keyboards == []


def test_renaming_profiles_and_configurations_updates_related_files(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    profile_id = service.create_profile("Old Name")
    combination_id = service.active_combination_id
    assert combination_id is not None
    crescendo_id = service.create_crescendo_config("Main")

    service.rename_combination_config(combination_id, "Default Set")
    service.rename_crescendo_config(crescendo_id, "Main Hall")
    service.rename_profile(profile_id, "New Name")

    directory = service.profile_store.directory
    assert (directory / "New Name.json").exists()
    assert list(directory.glob("New Name-COMB-Default Set-*.json"))
    assert list(directory.glob("New Name-CR-Main Hall-*.json"))
    assert not (directory / "Old Name.json").exists()
    assert not list(directory.glob("Old Name-COMB-*.json"))
    assert not list(directory.glob("Old Name-CR-*.json"))
    assert service.profile_store.load_profile(profile_id)["name"] == "New Name"
    assert {
        config["name"]
        for config in service.profile_store.load_profile(profile_id)[
            "crescendo_configs"
        ]
    } == {"Default", "Main Hall"}

    service.delete_profile(profile_id)
    assert list(directory.glob("*.json")) == []


def test_profile_names_are_safely_sanitized_and_collisions_are_rejected(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    service.create_profile("North/West: Hall")

    profile_files = [
        path.name
        for path in service.profile_store.directory.glob("*.json")
        if not path.name.startswith(".")
        and "-COMB-" not in path.name
        and "-CR-" not in path.name
    ]
    assert profile_files == ["North_West_ Hall.json"]
    with pytest.raises(ProfileStorageError, match="collision|already exists"):
        service.create_profile("North_West_ Hall")


def test_corrupt_profile_data_reports_a_readable_error(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    profile_id = service.create_profile("Hauptwerk")
    stored = service.profile_store.load_profile(profile_id)
    config = stored["combination_configs"][0]
    slots_path = (
        service.profile_store.directory
        / f"Hauptwerk-COMB-{config['name']}-{config['config_id'][:8]}.json"
    )
    slots_path.write_text("{broken", encoding="utf-8")

    with pytest.raises(ProfileStorageError, match="Could not read"):
        service.profile_store.load_profile(profile_id)


def test_legacy_combination_slots_migrate_to_a_named_set(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    keyboard = service.add_keyboard("Great", "Manual", "great")
    voice = service.add_voice(keyboard.object_id, "Principal")
    profile_id = service.create_profile("Legacy")
    service.set_voice_enabled(voice.voice_id, True)
    service.save_combination(23)

    directory = service.profile_store.directory
    profile_path = directory / "Legacy.json"
    profile_data = json.loads(profile_path.read_text(encoding="utf-8"))
    stored = service.profile_store.load_profile(profile_id)
    old_config = stored["combination_configs"][0]
    new_config_path = (
        directory
        / f"Legacy-COMB-{old_config['name']}-{old_config['config_id'][:8]}.json"
    )
    new_config_path.unlink()
    slots_filename = "Legacy-COMB-Slots.json"
    (directory / slots_filename).write_text(
        json.dumps(
            {
                "version": 1,
                "profile_id": profile_id,
                "slots": stored["slots"],
            }
        ),
        encoding="utf-8",
    )
    profile_data.pop("combination_configs")
    profile_data.pop("active_combination_id")
    profile_data["combination_file"] = slots_filename
    profile_path.write_text(json.dumps(profile_data), encoding="utf-8")

    service.load_profile(profile_id)
    migrated_id = service.active_combination_id
    assert migrated_id is not None
    assert service.combination_configurations[0]["name"] == "Default"
    assert service.combination_states(23).voice_states[voice.voice_id] is True

    service.save_combination_config()
    assert not (directory / slots_filename).exists()
    assert service.profile_store.load_profile(profile_id)[
        "active_combination_id"
    ] == migrated_id


def test_profile_version_is_bumped_and_version_1_profiles_still_load(tmp_path):
    from organizer.models.organ_objects import MidiControlAssignment, midi_control_id

    assert OrganService(tmp_path / "x.json").profile_store.VERSION == 13
    service = OrganService(tmp_path / "organizer.json")
    keyboard = service.add_keyboard("Great", "Manual", "great")
    voice = service.add_voice(keyboard.object_id, "Principal")
    profile_id = service.create_profile("Old")
    control_id = midi_control_id("voice", voice.voice_id)
    service.set_midi_assignment(control_id, MidiControlAssignment(2, 5, None, False))
    service.save_profile()

    directory = service.profile_store.directory
    for path in directory.glob("*.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        data["version"] = 1
        for item in data.get("state", {}).get("midi_assignments", {}).values():
            item.pop("host_confirms", None)
        path.write_text(json.dumps(data), encoding="utf-8")

    service.load_profile(profile_id)
    assert service.state.midi_assignments[control_id].host_confirms is False
    service.save_profile()
    saved = json.loads((directory / "Old.json").read_text(encoding="utf-8"))
    assert saved["version"] == 13


def test_tremolo_state_persists_in_profile_and_old_profiles_load(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    great = service.add_keyboard("Great", "Manual", "great")
    pedal = service.add_keyboard("Pedal", "Pedal", "pedal")
    profile_id = service.create_profile("Trem")
    service.set_tremolo_enabled(great.object_id, True)
    service.save_profile()

    service.set_tremolo_enabled(great.object_id, False)
    service.load_profile(profile_id)
    assert service.tremolo_enabled(great.object_id) is True
    assert service.tremolo_enabled(pedal.object_id) is False

    stripped = 0
    for path in service.profile_store.directory.rglob("*.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and "tremolos" in data.get("state", {}):
            data["state"].pop("tremolos")
            path.write_text(json.dumps(data), encoding="utf-8")
            stripped += 1
    assert stripped == 1
    service.load_profile(profile_id)
    assert set(service.state.tremolos) == {great.object_id, pedal.object_id}
    assert not service.tremolo_enabled(great.object_id)


def _slot_files(service):
    for path in service.profile_store.directory.rglob("*.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("slots"), list):
            yield path, data


def test_tremolo_in_stages_generals_and_slots_round_trips_in_profile(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    great = service.add_keyboard("Great", "Manual", "great")
    service.add_keyboard("Swell", "Manual", "swell")
    profile_id = service.create_profile("Trem")
    stage = service.add_crescendo_stage()
    service.set_crescendo_route(stage.stage_id, "tremolo", great.object_id, True)
    general = service.create_general("Tutti")
    service.set_general_tremolo_state(general.general_id, great.object_id, True)
    service.set_tremolo_enabled(great.object_id, True)
    service.save_combination(12)
    service.save_crescendo_config()
    service.save_profile()

    records = [
        slot
        for _path, data in _slot_files(service)
        for slot in data["slots"]
        if slot["number"] == 12
    ]
    assert records and all(
        slot["tremolo_states"] == [{"keyboard_id": great.object_id, "state": True}]
        for slot in records
    )
    # Slots without tremolo stay in the old shape (missing = all off).
    assert all(
        "tremolo_states" not in slot
        for _path, data in _slot_files(service)
        for slot in data["slots"]
        if slot["number"] == 13
    )

    service.set_tremolo_enabled(great.object_id, False)
    service.load_profile(profile_id)
    state = service.state
    assert state.crescendo_stages[0].tremolo_actions[great.object_id] is True
    assert state.generals[0].tremolo_states[great.object_id] is True
    assert service.combination_states(12).tremolo_states[great.object_id] is True


def test_slot_file_without_tremolo_states_loads(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    great = service.add_keyboard("Great", "Manual", "great")
    profile_id = service.create_profile("Old slots")
    service.set_tremolo_enabled(great.object_id, True)
    service.save_combination(4)
    service.save_profile()
    stripped = 0
    for path, data in _slot_files(service):
        for slot in data["slots"]:
            if slot.pop("tremolo_states", None) is not None:
                stripped += 1
        path.write_text(json.dumps(data), encoding="utf-8")
    assert stripped >= 1

    service.load_profile(profile_id)
    assert service.combination_states(4).tremolo_states == {great.object_id: False}


def test_invalid_slot_tremolo_states_are_rejected(tmp_path):
    from organizer.services.profile_validation import validate_slots

    store = SimpleNamespace(COMBINATION_COUNT=1)
    validate_slots(store, [{"number": 0, "voice_states": [], "coupler_states": []}])
    validate_slots(
        store,
        [
            {
                "number": 0,
                "voice_states": [],
                "coupler_states": [],
                "tremolo_states": [{"keyboard_id": "kb", "state": True}],
            }
        ],
    )
    for bad in ({}, [{"keyboard_id": 3, "state": True}], [{"keyboard_id": "kb"}]):
        with pytest.raises(ProfileStorageError):
            validate_slots(
                store,
                [
                    {
                        "number": 0,
                        "voice_states": [],
                        "coupler_states": [],
                        "tremolo_states": bad,
                    }
                ],
            )
