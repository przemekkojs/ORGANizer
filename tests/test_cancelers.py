import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from organizer.models import VoiceType
from organizer.services.midi_components.engine_adapter import EngineAdapter, voice_key
from organizer.services.organ_service import OrganService
from tests.fakes import FakeEngine


def _qt_app():
    from tests.fakes import qt_app

    return qt_app()


def _setup(tmp_path, voice_type=VoiceType.REED, enabled=True, adapter=True):
    _qt_app()
    organ = OrganService(tmp_path / "organizer.json")
    kb = organ.add_keyboard("Great", "Manual", "great-device")
    voice = organ.add_voice(kb.object_id, "Trompete", voice_type, "8")
    voice.enabled = enabled
    engine = FakeEngine()
    if adapter:
        EngineAdapter(engine, organ)
    return organ, kb, voice, engine


def test_engaging_reed_canceler_sends_host_off_only(tmp_path):
    organ, kb, voice, engine = _setup(tmp_path)
    assert organ.set_canceler("reed", kb.object_id, True) is True
    assert engine.unconfirmed == [(voice_key(voice.voice_id), 0, {"host"})]
    assert engine.requests == []
    assert voice.enabled is True
    assert voice.cancelled is True
    assert organ.canceler_state("reed", kb.object_id) is True


def test_releasing_canceler_sends_host_on_when_still_enabled(tmp_path):
    organ, kb, voice, engine = _setup(tmp_path)
    organ.set_canceler("reed", kb.object_id, True)
    organ.set_canceler("reed", kb.object_id, False)
    assert engine.unconfirmed[-1] == (voice_key(voice.voice_id), 1, {"host"})
    assert voice.cancelled is False


def test_general_canceler_wins_over_keyboard(tmp_path):
    organ, kb, voice, engine = _setup(tmp_path)
    organ.set_canceler("reed", "general", True)
    organ.set_canceler("reed", kb.object_id, True)
    sent = len(engine.unconfirmed)
    organ.set_canceler("reed", kb.object_id, False)
    assert len(engine.unconfirmed) == sent
    assert voice.cancelled is True


def test_flute_never_cancelled(tmp_path):
    organ, kb, voice, engine = _setup(tmp_path, VoiceType.FLUTE)
    organ.set_canceler("reed", kb.object_id, True)
    organ.set_canceler("mixture", kb.object_id, True)
    assert engine.unconfirmed == []
    assert voice.cancelled is False


def test_hand_toggle_while_cancelled_is_model_only(tmp_path):
    organ, kb, voice, engine = _setup(tmp_path, enabled=False)
    organ.set_canceler("reed", kb.object_id, True)
    assert engine.unconfirmed == []
    assert organ.set_voice_enabled(voice.voice_id, True) is True
    assert voice.enabled is True
    assert engine.requests == [] and engine.unconfirmed == []
    organ.set_canceler("reed", kb.object_id, False)
    assert engine.unconfirmed == [(voice_key(voice.voice_id), 1, {"host"})]


def test_type_change_into_reed_under_canceler_sends_off_and_back_sends_on(tmp_path):
    organ, kb, voice, engine = _setup(tmp_path, VoiceType.FLUTE)
    organ.set_canceler("reed", kb.object_id, True)
    organ.update_voice(voice.voice_id, voice_type=VoiceType.REED)
    assert engine.unconfirmed == [(voice_key(voice.voice_id), 0, {"host"})]
    organ.update_voice(voice.voice_id, voice_type=VoiceType.FLUTE)
    assert engine.unconfirmed[-1] == (voice_key(voice.voice_id), 1, {"host"})


def test_assign_to_cancelled_keyboard_sends_off_and_remove_sends_on(tmp_path):
    organ, kb, voice, engine = _setup(tmp_path)
    other = organ.add_keyboard("Swell", "Manual", "swell-device")
    organ.set_canceler("reed", other.object_id, True)
    assert engine.unconfirmed == []
    organ.assign_voice(other.object_id, voice.voice_id)
    assert engine.unconfirmed == [(voice_key(voice.voice_id), 0, {"host"})]
    organ.remove_voice(other.object_id, voice.voice_id)
    assert engine.unconfirmed[-1] == (voice_key(voice.voice_id), 1, {"host"})


def test_recall_and_crescendo_do_not_send_cancelled_voice(tmp_path):
    organ, kb, voice, engine = _setup(tmp_path, enabled=False)
    key = voice_key(voice.voice_id)
    organ.set_canceler("reed", kb.object_id, True)

    organ.set_combination_states({voice.voice_id: True}, {})
    assert voice.enabled is True
    assert engine.requests == [] and engine.unconfirmed == []

    voice.enabled = False
    organ.add_crescendo_stage()
    stage = organ.add_crescendo_stage()
    organ.set_crescendo_route(stage.stage_id, "voice", voice.voice_id, True)
    crescendo = organ.add_controller("Crescendo", "Crescendo", "pedal", cc=11)
    organ.set_value("Crescendo", crescendo.object_id, 127)
    assert voice.crescendo_enabled is True
    assert all(item[0] != key for item in engine.requests)
    assert engine.unconfirmed == []

    organ.set_canceler("reed", kb.object_id, False)
    assert engine.unconfirmed == [(key, 1, {"host"})]


def test_canceler_state_persists_and_refreshes_on_load(tmp_path):
    organ, kb, voice, _engine = _setup(tmp_path)
    organ.set_canceler("reed", kb.object_id, True)
    reloaded = OrganService(tmp_path / "organizer.json")
    assert reloaded.canceler_state("reed", kb.object_id) is True
    assert reloaded.state.voices[voice.voice_id].cancelled is True


def test_remove_keyboard_releases_its_cancelled_voice_state(tmp_path):
    organ, kb, voice, _engine = _setup(tmp_path)
    organ.set_canceler("reed", kb.object_id, True)
    organ.remove_keyboard(kb.object_id)
    assert voice.voice_id not in organ.state.voices


def test_without_requester_cancelers_are_model_only(tmp_path):
    organ, kb, voice, _engine = _setup(tmp_path, adapter=False)
    assert organ.set_canceler("mixture", "general", True) is True
    assert organ.canceler_state("mixture", "general") is True
    assert organ.set_canceler("reed", kb.object_id, True) is True
    assert voice.cancelled is True


def test_unknown_kind_or_keyboard_rejected(tmp_path):
    import pytest

    organ, kb, _voice, _engine = _setup(tmp_path)
    with pytest.raises(ValueError):
        organ.canceler_state("flute", kb.object_id)
    with pytest.raises(ValueError):
        organ.set_canceler("reed", "nope", True)
