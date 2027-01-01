from types import SimpleNamespace

from PySide6.QtWidgets import QPushButton

from organizer.models.organ_objects import Voice
from organizer.models.voice_types import VoiceType
from organizer.services.auto_width import auto_widths
from tests.test_voices_panel import _build, _close, _sliders


def _state(*voices, keyboards=None):
    keyboards = keyboards or [[v.voice_id for v in voices]]
    return SimpleNamespace(
        voices={v.voice_id: v for v in voices},
        keyboards=[SimpleNamespace(voice_ids=ids) for ids in keyboards])


def _voice(number, voice_type, footage, **extra):
    return Voice(number, f"v{number}", voice_type=voice_type, footage=footage, **extra)


def test_footage_and_family():
    voices = [_voice(1, VoiceType.PRINCIPAL, "8"), _voice(2, VoiceType.FLUTE, "8"),
              _voice(3, VoiceType.STRING, "8"), _voice(4, VoiceType.PRINCIPAL, "16"),
              _voice(5, VoiceType.PRINCIPAL, "4"), _voice(6, VoiceType.PRINCIPAL, "2"),
              _voice(7, VoiceType.PRINCIPAL, "1")]
    assert auto_widths(_state(*voices)) == {1: 0, 2: -10, 3: 10, 4: -20, 5: 20, 6: 40, 7: 60}


def test_equal_widths_are_spread_within_a_keyboard():
    voices = [_voice(n, VoiceType.PRINCIPAL, "8") for n in (1, 2, 3)]
    state = _state(*voices)
    assert sorted(auto_widths(state).values()) == [-4, 0, 4]
    assert auto_widths(state) == auto_widths(state)
    apart = _state(*voices[:2], keyboards=[[1], [2]])
    assert auto_widths(apart) == {1: 0, 2: 0}


def test_noise_voice_untouched():
    noise = _voice(1, VoiceType.PRINCIPAL, None, noise_role="blower")
    assert auto_widths(_state(noise)) == {}


def test_auto_width_button_sets_model_and_sliders(tmp_path):
    _app, organ, midi, window, _great, _s, reed, *_ = _build(tmp_path)
    try:
        organ.set_voice_width(reed.voice_id, 77)
        tabs = window.tab_widget
        tabs.setCurrentIndex([tabs.tabText(i) for i in range(tabs.count())].index("Registers"))
        window._render_all()
        window.findChild(QPushButton, "voices-auto-width").click()
        expected = auto_widths(organ.state)[reed.voice_id]
        assert organ.state.voices[reed.voice_id].width == expected != 77
        assert _sliders(window, reed.voice_id)[0].value() == expected
    finally:
        _close(window, midi)
