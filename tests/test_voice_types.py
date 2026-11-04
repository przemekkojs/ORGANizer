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
