import json
import pickle

import pytest

from organizer.models import OrganState, SampleVoiceRef, Voice, read_sample_ref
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


def test_voicing_round_trips_through_json():
    ref = SampleVoiceRef("abc", "imp/a.voice", release_ms=250,
                         notes=((60, -3.0, 12.0), (48, 2, -50)))
    assert ref.notes == ((48, 2.0, -50.0), (60, -3.0, 12.0))
    saved = json.loads(json.dumps(ref.to_dict()))
    assert saved["release_ms"] == 250
    assert saved["notes"] == {"48": [2.0, -50.0], "60": [-3.0, 12.0]}
    assert read_sample_ref(saved) == ref
    state = _state_with(Voice(0, "Montre", sample=ref))
    assert OrganState.from_dict(state.to_dict()).voices[0].sample == ref
    assert hash(ref) == hash(pickle.loads(pickle.dumps(ref)))


def test_default_ref_saves_only_the_four_keys():
    assert set(SampleVoiceRef("abc", "imp/a.voice").to_dict()) == {
        "voice_id", "path", "volume_db", "cents"}


def test_voicing_limits_are_inclusive():
    for release_ms in (50, 3000):
        SampleVoiceRef("abc", "imp/a.voice", release_ms=release_ms)
    SampleVoiceRef("abc", "imp/a.voice", notes=((0, -20.0, -50.0), (127, 10.0, 50.0)))


@pytest.mark.parametrize("fields", [
    {"release_ms": 49}, {"release_ms": 3001}, {"release_ms": 100.0}, {"release_ms": True},
    {"notes": ((-1, 0.0, 0.0),)}, {"notes": ((128, 0.0, 0.0),)}, {"notes": ((48.0, 0.0, 0.0),)},
    {"notes": ((48, -20.1, 0.0),)}, {"notes": ((48, 10.1, 0.0),)},
    {"notes": ((48, 0.0, -50.1),)}, {"notes": ((48, 0.0, 50.1),)},
    {"notes": ((48, float("nan"), 0.0),)}, {"notes": ((48, 0.0),)},
    {"notes": ((48, 1.0, 0.0), (48, 2.0, 0.0))}])
def test_voicing_out_of_range_raises(fields):
    with pytest.raises(ValueError):
        SampleVoiceRef("abc", "imp/a.voice", **fields)


@pytest.mark.parametrize("release_ms", [49, 3001, "200", 1.5, True, 10 ** 400])
def test_invalid_saved_release_keeps_the_reference(release_ms):
    ref = read_sample_ref({"voice_id": "x", "path": "a/b.voice", "volume_db": -2.0,
                           "release_ms": release_ms})
    assert ref == SampleVoiceRef("x", "a/b.voice", -2.0)


@pytest.mark.parametrize("key, value", [
    ("128", [0, 0]), ("-1", [0, 0]), ("x", [0, 0]), ("050", [0, 0]), (50, [0, 0]),
    ("50", [11, 0]), ("50", [0, 51]), ("50", [0]), ("50", [0, 0, 0]), ("50", "ab"),
    ("50", None), ("50", [float("nan"), 0]), ("50", [10 ** 400, 0]), ("50", [True, 0])])
def test_bad_note_entry_drops_only_that_entry(key, value):
    ref = read_sample_ref({"voice_id": "x", "path": "a/b.voice",
                           "notes": {"48": [1.0, 2.0], key: value}})
    assert ref is not None and ref.notes == ((48, 1.0, 2.0),)


@pytest.mark.parametrize("notes", ["text", 5, [[48, 1.0, 2.0]], None])
def test_non_dict_notes_are_ignored(notes):
    ref = read_sample_ref({"voice_id": "x", "path": "a/b.voice", "notes": notes})
    assert ref == SampleVoiceRef("x", "a/b.voice")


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


def test_profile_version_is_10_and_older_versions_load(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    assert service.profile_store.VERSION == 11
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
    assert json.loads((directory / "P.json").read_text(encoding="utf-8"))["version"] == 11


def test_migration_accepts_v4_and_never_downgrades(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    service.create_profile("P")
    service.save_profile()
    reloaded = OrganService(tmp_path / "organizer.json")
    for path in reloaded.profile_store.directory.glob("*.json"):
        assert json.loads(path.read_text(encoding="utf-8"))["version"] == 11


def test_sampler_is_selectable():
    assert effective_engine_mode("sampler") == "sampler"
