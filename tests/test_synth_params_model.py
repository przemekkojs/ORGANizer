"""Per-voice synth parameters: model, persistence and the engine message."""
import json
import os
import subprocess
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

from organizer.models.voice_types import VoiceType  # noqa: E402
from organizer.services.organ_service import OrganService  # noqa: E402
from organizer.services.sound_service import _voice_message  # noqa: E402
from sound.protocol import VoiceAdded, VoiceChanged  # noqa: E402
from tests.test_sound_service import Setup, wait_for  # noqa: E402


def make(tmp_path):
    organ = OrganService(tmp_path / "organizer.json")
    kb = organ.add_keyboard("Great", "Manual", "great")
    voice = organ.add_voice(kb.object_id, "Principal", VoiceType.PRINCIPAL, "8")
    return organ, voice


def _voice_dicts(node):
    if isinstance(node, dict):
        if "footage" in node and "id" in node and "type" in node:
            yield node
        for value in node.values():
            yield from _voice_dicts(value)
    elif isinstance(node, list):
        for value in node:
            yield from _voice_dicts(value)


def test_synth_params_round_trip(tmp_path):
    organ, voice = make(tmp_path)
    organ.set_voice_synth(voice.voice_id, {"brightness": 0.8})
    organ.save()
    reloaded = OrganService(tmp_path / "organizer.json")
    assert reloaded.state.voices[voice.voice_id].synth == {"brightness": 0.8}


def test_untouched_parameters_are_not_written(tmp_path):
    organ, voice = make(tmp_path)
    assert voice.synth == {}
    item = next(v for v in organ.state.to_dict()["voices"] if v["id"] == voice.voice_id)
    assert "synth" not in item


def test_invalid_synth_params_are_cleaned_on_load(tmp_path):
    organ, voice = make(tmp_path)
    organ.save()
    for path in tmp_path.rglob("*.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        hit = False
        for item in _voice_dicts(data):
            item["synth"] = {"aggression": 9, "x": 1, "width": "wide"}
            hit = True
        if hit:
            path.write_text(json.dumps(data), encoding="utf-8")
    reloaded = OrganService(tmp_path / "organizer.json")
    assert reloaded.state.voices[voice.voice_id].synth == {"aggression": 1.0}


def test_profile_without_synth_loads_with_defaults(tmp_path):
    organ, voice = make(tmp_path)
    organ.save()
    reloaded = OrganService(tmp_path / "organizer.json")
    assert reloaded.state.voices[voice.voice_id].synth == {}


def test_set_voice_synth_defers_the_save(tmp_path):
    organ, voice = make(tmp_path)
    organ.save()
    before = {p: p.read_text(encoding="utf-8") for p in tmp_path.rglob("*.json")}
    organ.set_voice_synth(voice.voice_id, {"volume_db": -6})
    assert {p: p.read_text(encoding="utf-8") for p in tmp_path.rglob("*.json")} == before
    organ.flush()
    assert any(p.read_text(encoding="utf-8") != before.get(p) for p in tmp_path.rglob("*.json"))
    # No change: not even dirty.
    organ.set_voice_synth(voice.voice_id, {"volume_db": -6})
    assert organ._dirty is False


def test_unknown_voice_is_ignored(tmp_path):
    organ, _voice = make(tmp_path)
    with pytest.raises(Exception):
        organ.set_voice_synth(250, {"width": 1.0})


def test_param_edit_sends_voice_changed(tmp_path):
    setup = Setup(tmp_path)
    setup.run()
    setup.organ.set_voice_synth(setup.v1.voice_id, {"brightness": 0.8})
    setup.service.sync()
    assert wait_for(lambda: setup.process.messages(VoiceChanged))
    changed = setup.process.messages(VoiceChanged)
    assert changed == [VoiceChanged(setup.v1.voice_id, "Principal", "principal", "8",
                                    synth=(("brightness", 0.8), ("volume_db", 2.0)))]  # the name adds +2 dB


def test_app_process_stays_numpy_free():
    code = ("import sys; import organizer.models.organ_objects, "
            "organizer.services.sound_service; "
            "sys.exit(1 if 'numpy' in sys.modules else 0)")
    assert subprocess.run([sys.executable, "-c", code]).returncode == 0


def test_a_hand_value_equal_to_the_default_is_kept(tmp_path):
    organ, voice = make(tmp_path)
    organ.set_voice_synth(voice.voice_id, {"brightness": 0.5})
    organ.save()
    reloaded = OrganService(tmp_path / "organizer.json")
    assert reloaded.state.voices[voice.voice_id].synth == {"brightness": 0.5}


def test_voice_message_carries_the_name_preset(tmp_path):
    organ, voice = make(tmp_path)
    voice.name = "Dulzian"
    assert dict(_voice_message(VoiceAdded, voice).synth)["nasal"] == 0.7
    voice.name = "Głos"
    assert _voice_message(VoiceChanged, voice).synth == ()
