"""Removing a keyboard or a voice must not leave a profile that cannot load:
combination sets and Crescendo configurations may not name what is gone."""

import json

from organizer.services.organ_service import OrganService


def _organ(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    service.create_empty_profile("Organ")
    great = service.add_keyboard("Great", "Manual", "great")
    swell = service.add_keyboard("Swell", "Manual", "swell")
    kept = service.add_voice(great.object_id, "Principal")
    gone = service.add_voice(swell.object_id, "Flute")
    return service, great, swell, kept, gone


def test_profile_loads_after_a_keyboard_of_a_saved_combination_is_removed(tmp_path):
    service, great, swell, kept, _ = _organ(tmp_path)
    service.set_voice_enabled(kept.voice_id, True)
    service.save_combination(3)

    service.remove_keyboard(swell.object_id)
    service.save_profile()
    service.load_profile(service.active_profile_id)

    preset = service.state.combination_presets[3]
    assert preset.voice_states[kept.voice_id] is True
    assert set(preset.coupler_states) <= {c.key for c in service.state.couplers}


def test_other_sets_and_configurations_lose_the_removed_keyboard_too(tmp_path):
    service, great, swell, kept, gone = _organ(tmp_path)
    stage = service.add_crescendo_stage()
    service.set_crescendo_route(stage.stage_id, "voice", gone.voice_id, True)
    service.set_crescendo_route(
        stage.stage_id, "coupler", (swell.object_id, great.object_id, 0), True
    )
    service.save_crescendo_config()
    default_crescendo = service.active_crescendo_id
    service.create_crescendo_config("Other")
    default_set = service.active_combination_id
    service.save_combination(3)
    service.create_combination_config("Other")

    service.remove_keyboard(swell.object_id)
    # Usable at once, before any profile write.
    service.load_combination_config(default_set)
    service.save_profile()
    service.load_profile(service.active_profile_id)

    service.load_combination_config(default_set)
    preset = service.state.combination_presets[3]
    assert gone.voice_id not in preset.voice_states
    service.load_crescendo_config(default_crescendo)
    actions = service.state.crescendo_stages[0]
    assert gone.voice_id not in actions.voice_actions
    stored = service.profile_store.load_profile(service.active_profile_id)
    assert swell.object_id not in json.dumps(
        [stored["combination_configs"], stored["crescendo_configs"]]
    )


def test_an_already_broken_profile_loads_without_the_unknown_entries(tmp_path):
    service, great, swell, kept, _ = _organ(tmp_path)
    service.add_crescendo_stage()
    service.save_crescendo_config()
    service.create_crescendo_config("Other")
    service.save_combination(3)
    service.create_combination_config("Other")
    service.save_profile()
    profile_id = service.active_profile_id

    coupler = {
        "source_id": "gone", "destination_id": great.object_id,
        "octave_shift": 0, "state": True,
    }
    voice = {"voice_id": 200, "state": True}
    broken = 0
    for path in tmp_path.rglob("*.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        if "-COMB-" in path.name:
            data["slots"][3]["coupler_states"].append(coupler)
            data["slots"][3]["voice_states"].append(voice)
        elif "-CR-" in path.name and data["stages"]:
            data["stages"][0]["coupler_actions"].append(coupler)
            data["stages"][0]["voice_actions"].append(voice)
        else:
            continue
        broken += 1
        path.write_text(json.dumps(data), encoding="utf-8")
    assert broken >= 4

    restored = OrganService(tmp_path / "organizer.json")
    restored.load_profile(profile_id)
    restored.save_profile()

    assert not restored.profile_storage_errors
    stored = restored.profile_store.load_profile(profile_id)
    text = json.dumps([stored["combination_configs"], stored["crescendo_configs"]])
    assert '"gone"' not in text
    assert '"voice_id": 200' not in text
    assert kept.voice_id in restored.state.combination_presets[3].voice_states
