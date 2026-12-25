"""A voice the synth plays inside a sampled instrument: model, profile, menu, messages."""
import json

import pytest

from organizer.models.sample_ref import SampleVoiceRef
from organizer.services.organ_service import OrganService
from organizer.services.sound_service import _voice_message
from sound.protocol import VoiceAdded
from tests.test_sampler_ui import win  # noqa: F401 - fixture


def _voice(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    keyboard = service.add_keyboard("Great", "Manual", "great")
    return service, service.add_voice(keyboard.object_id, "Gamba")


def test_the_flag_is_kept_in_the_profile_only_when_set(tmp_path):
    service, voice = _voice(tmp_path)
    assert voice.synthesized is False
    assert "synthesized" not in service.state.to_dict()["voices"][0]
    service.set_voice_synthesized(voice.voice_id, True)
    profile_id = service.create_profile("P")
    service.save_profile()
    service.load_profile(profile_id)
    assert service.state.voices[voice.voice_id].synthesized is True
    assert service.profile_store.VERSION == 13
    path = next((tmp_path / "profiles").rglob("P.json"), None)
    if path is not None:
        assert json.loads(path.read_text(encoding="utf-8"))["version"] == 13


def test_a_noise_voice_cannot_be_synthesized_and_the_other_way_round(tmp_path):
    service, voice = _voice(tmp_path)
    service.set_voice_noise_role(voice.voice_id, "blower")
    with pytest.raises(ValueError):
        service.set_voice_synthesized(voice.voice_id, True)
    service.set_voice_noise_role(voice.voice_id, None)
    service.set_voice_synthesized(voice.voice_id, True)
    with pytest.raises(ValueError):
        service.set_voice_noise_role(voice.voice_id, "key")


def test_the_engine_is_told_the_flag(tmp_path):
    service, voice = _voice(tmp_path)
    assert _voice_message(VoiceAdded, voice).synthesized is False
    service.set_voice_synthesized(voice.voice_id, True)
    assert _voice_message(VoiceAdded, voice).synthesized is True


def test_the_menu_of_a_synthesized_voice(win):  # noqa: F811
    voice = win._voice
    assert win._voice_menu_actions(voice) == [
        "Assign MIDI...", "Synthesized", "Sample voice...", "Noise role"]
    win._set_synthesized(voice, True)
    assert voice.synthesized is True
    assert win._voice_menu_actions(voice) == ["Assign MIDI...", "Synthesized", "Parameters...", "Match to sample set..."]
    win._set_synthesized(voice, False)
    assert "Sample voice..." in win._voice_menu_actions(voice)


def test_a_noise_voice_offers_no_synthesized_item(win):  # noqa: F811
    voice = win._voice
    win._set_noise_role(voice, "stop")
    assert "Synthesized" not in win._voice_menu_actions(voice)


def test_the_flag_is_not_offered_and_kept_in_synth_mode(win):  # noqa: F811
    voice = win._voice
    win._set_synthesized(voice, True)
    win.organ_service.state.engine_mode = "synth"
    assert win._voice_menu_actions(voice) == ["Assign MIDI...", "Parameters..."]
    win.organ_service.state.engine_mode = "sampler"
    assert voice.synthesized is True


def test_a_synthesized_voice_is_not_marked_silent(win):  # noqa: F811
    voice = win._voice
    voice.sample = None
    assert win.sound_service.voice_silence(voice.voice_id) == "no-sample"
    win._set_synthesized(voice, True)
    assert win.sound_service.voice_silence(voice.voice_id) is None
    voice.sample = SampleVoiceRef("a", "i/a.voice")
    assert win.sound_service.voice_silence(voice.voice_id) is None
