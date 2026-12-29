"""Floating Division and accessory switches in Generals, Crescendo,
combinations, divisionals, Cancel/Reset/Panic and saved profiles."""
import json
import random

import pytest

from organizer.models import OrganState
from organizer.models.aux_registers import accessory_key, couple_key, stop_key
from organizer.services.combination_controller import CombinationController
from organizer.services.organ_service import OrganService
from organizer.services.profile_store import ProfileStore

STOP = stop_key(257)


def _organ(tmp_path):
    organ = OrganService(tmp_path / "organizer.json")
    great = organ.add_keyboard("Great", "Manual", "a")
    swell = organ.add_keyboard("Swell", "Manual", "b")
    organ.add_voice(great.object_id, "Principal 8")
    keys = [STOP, couple_key(great.object_id),
            accessory_key("glocken", great.object_id),
            accessory_key("bells", swell.object_id)]
    return organ, great, swell, keys


def _on(organ, keys):
    for key in keys:
        organ.set_aux_enabled(key, True)


def _effective(organ, keys):
    return [organ.aux_effective(key) for key in keys]


def _hand(organ, keys):
    return [organ.aux_enabled(key) for key in keys]


def _heard(organ):
    heard = []
    organ.add_aux_listener(heard.append)
    return heard


def test_a_general_holds_the_switches(tmp_path):
    organ, _great, _swell, keys = _organ(tmp_path)
    general = organ.create_general("Full")
    organ.set_general_aux_state(general.general_id, keys[0], True)
    organ.set_general_aux_state(general.general_id, keys[2], True)
    heard = _heard(organ)
    organ.set_general_active(general.general_id, True)
    assert _effective(organ, keys) == [True, False, True, False]
    assert _hand(organ, keys) == [False] * 4
    assert sorted(heard) == sorted([keys[0], keys[2]])
    organ.set_general_active(general.general_id, False)
    assert _effective(organ, keys) == [False] * 4
    assert sorted(heard) == sorted([keys[0], keys[2]] * 2)
    loaded = OrganState.from_dict(organ.state.to_dict()).generals[0]
    assert [loaded.aux_states[key] for key in keys] == [True, False, True, False]


def test_a_general_refuses_an_unknown_switch(tmp_path):
    organ, _great, _swell, _keys = _organ(tmp_path)
    general = organ.create_general("Full")
    with pytest.raises(ValueError):
        organ.set_general_aux_state(general.general_id, "acc:glocken:nope", True)


def test_a_checked_stage_cascades_and_the_crescendo_plays_it(tmp_path):
    organ, _great, _swell, keys = _organ(tmp_path)
    stages = [organ.add_crescendo_stage() for _ in range(3)]
    organ.set_crescendo_route(stages[1].stage_id, "aux", keys[0], True)
    assert [s.aux_actions[keys[0]] for s in organ.state.crescendo_stages] == [
        False, True, True]
    organ.set_crescendo_route(stages[1].stage_id, "aux", keys[0], False)
    assert [s.aux_actions[keys[0]] for s in organ.state.crescendo_stages] == [
        False, False, True]
    assert organ.add_crescendo_stage().aux_actions[keys[0]] is True

    loaded = OrganState.from_dict(organ.state.to_dict())
    assert [s.aux_actions.get(keys[0], False) for s in loaded.crescendo_stages] == [
        False, False, True, True]

    heard = _heard(organ)
    crescendo = organ.state.crescendo.object_id

    def move(value):
        # As the window does it; its snapshot has no switches in it.
        before = organ.effective_state_snapshot()[:3]
        organ.set_value("Crescendo", crescendo, value)
        organ.flush_effective_changes(before)

    move(127)
    assert organ.aux_effective(keys[0]) and not organ.aux_enabled(keys[0])
    move(0)
    assert not organ.aux_effective(keys[0])
    assert heard == [keys[0], keys[0]]


def test_a_combination_stores_and_recalls_them(tmp_path):
    organ, _great, _swell, keys = _organ(tmp_path)
    _on(organ, keys)
    organ.save_combination(5)
    for key in keys:
        organ.set_aux_enabled(key, False)
    controller = CombinationController(organ)
    organ.set_selected_combination(5)
    controller.trigger()
    assert _hand(organ, keys) == [True] * 4
    organ.set_selected_combination(6)
    controller.trigger()  # an empty number: everything off
    assert _hand(organ, keys) == [False] * 4


def test_a_divisional_stores_the_keyboards_accessories_only(tmp_path):
    organ, great, _swell, keys = _organ(tmp_path)
    _on(organ, keys)
    organ.save_divisional(3, great.object_id, 0)
    stored = organ.state.combination_presets[3].divisionals[great.object_id, 0]
    assert [key for key, on in stored.aux_states.items() if on] == [keys[2]]
    assert all(key.startswith("acc:") and key.endswith(great.object_id)
               for key in stored.aux_states)
    for key in keys:
        organ.set_aux_enabled(key, False)
    organ.recall_divisional(3, great.object_id, 0)
    assert _hand(organ, keys) == [False, False, True, False]


def test_pistons_and_random_voices_leave_them_to_the_hand(tmp_path):
    organ, _great, _swell, keys = _organ(tmp_path)
    _on(organ, keys[:2])
    heard = _heard(organ)
    organ.set_piston("tt", True)
    assert _effective(organ, keys) == [True, True, False, False]
    organ.random_registration(random.Random(1))
    assert _effective(organ, keys) == [True, True, False, False]
    assert heard == []


@pytest.mark.parametrize("end", ["cancel", "reset", "panic"])
def test_cancel_reset_and_panic_switch_them_off(tmp_path, end):
    organ, _great, _swell, keys = _organ(tmp_path)
    general = organ.create_general("Full")
    organ.set_general_aux_state(general.general_id, keys[0], True)
    organ.set_general_active(general.general_id, True)
    _on(organ, keys)
    organ.set_general_active(general.general_id, False)
    if end == "panic":
        organ.set_general_active(general.general_id, True)
        organ.panic_reset_registers()
    else:
        getattr(CombinationController(organ), end)()
    assert _effective(organ, keys) == [False] * 4


def _saved(organ):
    organ.set_voice_width(257, 40)
    organ.set_voice_synth(258, {"brightness": 0.3})
    return organ.create_profile("Instrument")


def test_a_saved_profile_keeps_the_switches_and_the_fixed_voices(tmp_path):
    organ, _great, _swell, keys = _organ(tmp_path)
    _on(organ, keys)
    organ.save_combination(1)
    organ.set_aux_enabled(keys[1], False)
    profile_id = _saved(organ)
    assert ProfileStore.VERSION == 15
    assert [v["id"] for v in organ.state.to_dict()["fixed_voices"]] == [257, 258]
    organ.create_empty_profile("Other")
    assert "aux" not in organ.state.to_dict()
    assert "fixed_voices" not in organ.state.to_dict()
    organ.load_profile(profile_id)
    assert _hand(organ, keys) == [True, False, True, True]
    assert organ.state.voice(257).width == 40
    assert organ.state.voice(258).synth == {"brightness": 0.3}
    assert organ.combination_states(1).aux_states[keys[1]] is True


def test_a_version_14_profile_loads_with_everything_off(tmp_path, monkeypatch):
    organ, _great, _swell, keys = _organ(tmp_path)
    monkeypatch.setattr(ProfileStore, "VERSION", 14)
    profile_id = organ.create_profile("Old")
    monkeypatch.undo()
    files = list((tmp_path / "profiles").glob("*.json"))
    assert any(json.loads(f.read_text("utf-8")).get("version") == 14 for f in files)
    organ.load_profile(profile_id)
    assert _effective(organ, keys) == [False] * 4


def test_removing_a_keyboard_drops_its_switches_everywhere(tmp_path):
    organ, great, _swell, keys = _organ(tmp_path)
    _on(organ, keys)
    general = organ.create_general("Full")
    organ.set_general_aux_state(general.general_id, keys[2], True)
    stage = organ.add_crescendo_stage()
    organ.set_crescendo_route(stage.stage_id, "aux", keys[2], True)
    organ.save_combination(1)
    organ.remove_keyboard(great.object_id)
    state = organ.state
    for states in (state.aux, state.generals[0].aux_states,
                   state.crescendo_stages[0].aux_actions,
                   state.combination_presets[1].aux_states):
        assert not [key for key in states if great.object_id in key]
    stored = json.dumps(state.to_dict())
    assert f"couple:{great.object_id}" not in stored
    assert f"acc:glocken:{great.object_id}" not in stored
    organ.set_selected_combination(1)
    CombinationController(organ).trigger()
    assert organ.aux_enabled(STOP)
