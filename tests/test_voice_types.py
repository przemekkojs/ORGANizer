from fractions import Fraction

import pytest

from organizer.models import OrganKeyboard, OrganState, Voice
from organizer.models.voice_types import (
    VoiceType,
    footage_value,
    normalize_footage,
    voice_label,
    voice_sort_key,
)


@pytest.mark.parametrize(
    "text, expected",
    [("8", "8"), ("8'", "8"), (" 2  2/3' ", "2 2/3"), ("1/2", "1/2"),
     ("", None), (None, None), ("   ", None)],
)
def test_normalize_footage(text, expected):
    assert normalize_footage(text) == expected


@pytest.mark.parametrize("text", ["IV", "8''", "2/", "abc"])
def test_normalize_footage_rejects(text):
    with pytest.raises(ValueError):
        normalize_footage(text)


def test_footage_value():
    assert footage_value("2 2/3") == Fraction(8, 3)
    assert footage_value(None) is None


def test_voice_label():
    assert voice_label(Voice(0, "Principal", footage="8")) == "Principal 8'"
    assert voice_label(Voice(0, "Mixtur IV", voice_type=VoiceType.MIXTURE)) == "Mixtur IV"


def test_voice_sort_order():
    voices = [
        Voice(1, "Trompete", footage="8", voice_type=VoiceType.REED),
        Voice(2, "Mixtur", voice_type=VoiceType.MIXTURE),
        Voice(3, "Bourdon", footage="16", voice_type=VoiceType.FLUTE),
        Voice(4, "Principal", footage="8", voice_type=VoiceType.PRINCIPAL),
        Voice(5, "Gamba", footage="8", voice_type=VoiceType.STRING),
        Voice(6, "Flöte", footage="8", voice_type=VoiceType.FLUTE),
        Voice(7, "Quinte", footage="2 2/3", voice_type=VoiceType.PRINCIPAL),
    ]
    ordered = [voice_label(v) for v in sorted(voices, key=voice_sort_key)]
    assert ordered == [
        "Bourdon 16'", "Flöte 8'", "Gamba 8'", "Principal 8'",
        "Trompete 8'", "Quinte 2 2/3'", "Mixtur",
    ]


def test_cancelled_voice_is_not_enabled():
    voice = Voice(0, "X", enabled=True, crescendo_enabled=True, cancelled=True)
    assert voice.is_enabled is False


def _state():
    voices = {
        0: Voice(0, "Trompete", voice_type=VoiceType.REED),
        1: Voice(1, "Flöte", voice_type=VoiceType.FLUTE),
        2: Voice(2, "Mixtur", voice_type=VoiceType.MIXTURE),
    }
    kbs = [
        OrganKeyboard("a", "A", "manual", "d", 1, voice_ids=[0, 1, 2], coupler_slot=0),
        OrganKeyboard("b", "B", "manual", "d", 2, voice_ids=[0], coupler_slot=1),
    ]
    return OrganState(keyboards=kbs, voices=voices)


def test_refresh_cancellations_keyboard():
    state = _state()
    state.keyboards[0].reed_off = True
    state.refresh_cancellations()
    assert state.voices[0].cancelled
    assert not state.voices[1].cancelled
    assert not state.voices[2].cancelled


def test_refresh_cancellations_general_mixture():
    state = _state()
    state.general_mixture_off = True
    state.refresh_cancellations()
    assert state.voices[2].cancelled
    assert not state.voices[0].cancelled


def test_reed_on_two_keyboards_cancelled_by_one():
    state = _state()
    state.keyboards[1].reed_off = True
    state.refresh_cancellations()
    assert state.voices[0].cancelled


def test_round_trip():
    state = _state()
    state.voices[0].footage = "8"
    state.keyboards[0].reed_off = True
    state.keyboards[1].mixture_off = True
    state.general_reed_off = True
    state.general_mixture_off = True
    loaded = OrganState.from_dict(state.to_dict())
    assert loaded.voices[0].voice_type is VoiceType.REED
    assert loaded.voices[0].footage == "8"
    assert loaded.keyboards[0].reed_off and not loaded.keyboards[0].mixture_off
    assert loaded.keyboards[1].mixture_off
    assert loaded.general_reed_off and loaded.general_mixture_off
    assert loaded.voices[0].cancelled


def test_legacy_voice_dict_defaults():
    data = _state().to_dict()
    for v in data["voices"]:
        v.pop("type", None)
        v.pop("footage", None)
    loaded = OrganState.from_dict(data)
    assert loaded.voices[0].voice_type is VoiceType.PRINCIPAL
    assert loaded.voices[0].footage is None


def test_unknown_type_raises():
    data = _state().to_dict()
    data["voices"][0]["type"] = "bogus"
    with pytest.raises(ValueError):
        OrganState.from_dict(data)


# --- service section -------------------------------------------------------

from organizer.services.organ_service import OrganService  # noqa: E402


def _service(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    kb = service.add_keyboard("Great", "Manual", "dev", 1)
    return service, kb


def test_add_voice_stores_type_and_normalized_footage(tmp_path):
    service, kb = _service(tmp_path)
    voice = service.add_voice(kb.object_id, "Trompete", VoiceType.REED, "8'")
    assert voice.footage == "8"
    assert voice.voice_type is VoiceType.REED


def test_update_voice_clears_footage_with_none(tmp_path):
    service, kb = _service(tmp_path)
    voice = service.add_voice(kb.object_id, "Trompete", VoiceType.REED, "8")
    service.update_voice(voice.voice_id, footage=None)
    assert voice.footage is None


def test_update_voice_bad_footage_leaves_voice_unchanged(tmp_path):
    service, kb = _service(tmp_path)
    voice = service.add_voice(kb.object_id, "Trompete", VoiceType.REED, "8")
    with pytest.raises(ValueError):
        service.update_voice(voice.voice_id, name="New", footage="IV")
    assert voice.footage == "8"
    assert voice.name == "Trompete"


def test_voices_for_keyboard_sorted_but_storage_order_kept(tmp_path):
    service, kb = _service(tmp_path)
    small = service.add_voice(kb.object_id, "Octave", VoiceType.PRINCIPAL, "4")
    big = service.add_voice(kb.object_id, "Bourdon", VoiceType.FLUTE, "16")
    assert [v.voice_id for v in service.voices_for_keyboard(kb.object_id)] == [
        big.voice_id, small.voice_id,
    ]
    assert kb.voice_ids == [small.voice_id, big.voice_id]


def test_type_and_footage_survive_reload(tmp_path):
    service, kb = _service(tmp_path)
    voice = service.add_voice(kb.object_id, "Mixtur", VoiceType.MIXTURE, "1 1/3")
    reloaded = OrganService(tmp_path / "organizer.json")
    loaded = reloaded.state.voices[voice.voice_id]
    assert loaded.voice_type is VoiceType.MIXTURE
    assert loaded.footage == "1 1/3"
