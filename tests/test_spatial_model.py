"""Voice width and keyboard positions: model, profile and service."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import json

import pytest

from organizer.models import OrganState
from organizer.services.organ_service import OrganService


def _organ(tmp_path):
    organ = OrganService(tmp_path / "organizer.json")
    pedal = organ.add_keyboard("Pedal", "Pedal", "pedal-device")
    great = organ.add_keyboard("Great", "Manual", "great-device")
    voice = organ.add_voice(great.object_id, "Principal")
    return organ, pedal, great, voice


def _keyboard(state, object_id):
    return next(k for k in state.keyboards if k.object_id == object_id)


def test_defaults_add_no_keys(tmp_path):
    organ, *_ = _organ(tmp_path)
    data = organ.state.to_dict()
    assert all("width" not in v for v in data["voices"])
    assert all(not any(key.startswith("position_") for key in k) for k in data["keyboards"])


def test_pedal_stands_at_the_bottom_by_default(tmp_path):
    organ, pedal, great, _voice = _organ(tmp_path)
    loaded = OrganState.from_dict(organ.state.to_dict())
    pedal_at = _keyboard(loaded, pedal.object_id).placement()
    great_at = _keyboard(loaded, great.object_id).placement()
    assert (pedal_at.lr, pedal_at.height, pedal_at.depth, pedal_at.pedal) == (
        "center", "bottom", "middle", True)
    assert (great_at.height, great_at.pedal) == ("middle", False)


def test_width_is_clamped_and_round_trips(tmp_path):
    organ, _pedal, _great, voice = _organ(tmp_path)
    organ.set_voice_width(voice.voice_id, 250)
    assert organ.state.voices[voice.voice_id].width == 100
    loaded = OrganState.from_dict(organ.state.to_dict())
    assert loaded.voices[voice.voice_id].width == 100
    with pytest.raises(ValueError):
        organ.set_voice_width(999, 10)


def test_positions_store_only_what_differs_from_the_default(tmp_path):
    organ, pedal, great, _voice = _organ(tmp_path)
    organ.set_keyboard_position(pedal.object_id, "height", "bottom")
    assert pedal.position_height is None
    organ.set_keyboard_position(pedal.object_id, "height", "middle")
    organ.set_keyboard_position(great.object_id, "lr", "left")
    organ.set_keyboard_position(great.object_id, "depth", "far")
    loaded = OrganState.from_dict(organ.state.to_dict())
    assert _keyboard(loaded, pedal.object_id).placement().height == "middle"
    great_at = _keyboard(loaded, great.object_id).placement()
    assert (great_at.lr, great_at.depth) == ("left", "far")


@pytest.mark.parametrize("axis, value", [("side", "left"), ("lr", "middle"), ("depth", "behind")])
def test_unknown_axis_or_value_raises(tmp_path, axis, value):
    organ, _pedal, great, _voice = _organ(tmp_path)
    with pytest.raises(ValueError):
        organ.set_keyboard_position(great.object_id, axis, value)


@pytest.mark.parametrize("width, expected", [(500, 100), (-500, -100), ("x", 0), (True, 0), (12.5, 0)])
def test_hand_edited_width_loads(tmp_path, width, expected):
    organ, _pedal, _great, voice = _organ(tmp_path)
    data = organ.state.to_dict()
    data["voices"][0]["width"] = width
    assert OrganState.from_dict(data).voices[voice.voice_id].width == expected


@pytest.mark.parametrize("value", ["behind", 3, None, []])
def test_hand_edited_position_loads_as_default(tmp_path, value):
    organ, _pedal, great, _voice = _organ(tmp_path)
    data = organ.state.to_dict()
    data["keyboards"][1]["position_depth"] = value
    assert _keyboard(OrganState.from_dict(data), great.object_id).position_depth is None


def test_rename_and_new_device_keep_the_positions(tmp_path):
    organ, _pedal, great, _voice = _organ(tmp_path)
    organ.set_keyboard_position(great.object_id, "lr", "right")
    organ.rename_keyboard(great.object_id, "Hauptwerk")
    organ.assign_keyboard(great.object_id, "other-device", 3)
    assert _keyboard(organ.state, great.object_id).placement().lr == "right"


def test_deferred_changes_reach_the_profile_with_the_current_version(tmp_path):
    organ, _pedal, great, voice = _organ(tmp_path)
    organ.set_voice_width(voice.voice_id, -40)
    organ.set_keyboard_position(great.object_id, "depth", "near")
    organ.flush()
    reloaded = OrganService(tmp_path / "organizer.json")
    assert reloaded.state.voices[voice.voice_id].width == -40
    assert _keyboard(reloaded.state, great.object_id).position_depth == "near"
    assert reloaded.profile_store.VERSION == 10


def _with_profile(tmp_path):
    organ = OrganService(tmp_path / "organizer.json")
    profile = organ.create_empty_profile("P")
    great = organ.add_keyboard("Great", "Manual", "great-device")
    voice = organ.add_voice(great.object_id, "Principal")
    organ.save_profile()
    return organ, profile, great.object_id, voice.voice_id


def _reopened(tmp_path, voice_id, keyboard_id):
    state = OrganService(tmp_path / "organizer.json").state
    return state.voices[voice_id].width, _keyboard(state, keyboard_id).position_lr


def test_width_and_position_survive_a_restart_of_an_active_profile(tmp_path):
    organ, _profile, keyboard_id, voice_id = _with_profile(tmp_path)
    organ.set_voice_width(voice_id, 60)
    organ.set_keyboard_position(keyboard_id, "lr", "left")
    organ.flush()  # what closing the window does
    assert _reopened(tmp_path, voice_id, keyboard_id) == (60, "left")


def test_a_position_is_written_at_once(tmp_path):
    organ, _profile, keyboard_id, voice_id = _with_profile(tmp_path)
    organ.set_keyboard_position(keyboard_id, "lr", "right")
    assert _reopened(tmp_path, voice_id, keyboard_id) == (0, "right")


def test_switching_profiles_keeps_the_width(tmp_path):
    organ, profile, _keyboard_id, voice_id = _with_profile(tmp_path)
    organ.set_voice_width(voice_id, -30)
    organ.create_empty_profile("Other")
    organ.load_profile(profile)
    assert organ.state.voices[voice_id].width == -30
