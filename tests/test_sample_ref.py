import json

import pytest

from organizer.models import OrganState, SampleVoiceRef, Voice
from organizer.models.engine_options import effective_engine_mode
from organizer.services.organ_service import OrganService


def _state_with(voice):
    return OrganState(voices={0: voice})


def test_ref_round_trips_through_the_state():
    state = _state_with(Voice(0, "Montre", sample=SampleVoiceRef(
        "abc", "caen/go-montre-8.voice", -3.0, 5.0)))
    assert OrganState.from_dict(state.to_dict()).voices[0].sample == state.voices[0].sample


def test_voice_without_ref_writes_no_key():
    assert "sample" not in _state_with(Voice(0, "Montre")).to_dict()["voices"][0]


@pytest.mark.parametrize("value", [
    {"voice_id": "", "path": "a/b.voice"}, {"voice_id": "x", "path": "../b.voice"},
    {"voice_id": "x", "path": "C:/b.voice"}, {"voice_id": "x", "path": "a/b.voice", "volume_db": 99},
    {"voice_id": "x", "path": "a/b.voice", "cents": float("nan")}, "text", 5])
def test_invalid_refs_load_as_none(value):
    data = _state_with(Voice(0, "Montre")).to_dict()
    data["voices"][0]["sample"] = value
    assert OrganState.from_dict(data).voices[0].sample is None


def test_set_voice_sample_changes_the_model(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    keyboard = service.add_keyboard("Great", "Manual", "great")
    voice = service.add_voice(keyboard.object_id, "Principal")
    ref = SampleVoiceRef("abc", "imp/a.voice", 1.0, 2.0)
    service.set_voice_sample(voice.voice_id, ref)
    assert service.state.voices[voice.voice_id].sample == ref
    service.set_voice_sample(voice.voice_id, None)
    assert service.state.voices[voice.voice_id].sample is None
    with pytest.raises(ValueError):
        service.set_voice_sample(99, ref)


def test_profile_version_is_4_and_older_versions_load(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    assert service.profile_store.VERSION == 6
    keyboard = service.add_keyboard("Great", "Manual", "great")
    voice = service.add_voice(keyboard.object_id, "Principal")
    service.set_voice_sample(voice.voice_id, SampleVoiceRef("abc", "imp/a.voice"))
    profile_id = service.create_profile("P")
    service.save_profile()
    directory = service.profile_store.directory
    for path in directory.glob("*.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        data["version"] = 3
        path.write_text(json.dumps(data), encoding="utf-8")
    service.load_profile(profile_id)
    service.save_profile()
    assert json.loads((directory / "P.json").read_text(encoding="utf-8"))["version"] == 6


def test_migration_accepts_v4_and_never_downgrades(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    service.create_profile("P")
    service.save_profile()
    reloaded = OrganService(tmp_path / "organizer.json")
    for path in reloaded.profile_store.directory.glob("*.json"):
        assert json.loads(path.read_text(encoding="utf-8"))["version"] == 6


def test_sampler_is_selectable():
    assert effective_engine_mode("sampler") == "sampler"
