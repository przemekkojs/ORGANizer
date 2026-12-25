"""The ready synth instruments and creating profiles from them."""

from fractions import Fraction

import pytest

from organizer.models import UNASSIGNED_DEVICE, VoiceType
from organizer.models.voice_types import footage_value
from organizer.services import templates
from organizer.services.midi_service import MidiService
from organizer.services.organ_service import OrganService
from sound.synth.presets import suggest
from tests.fakes import FakeRtMidi, qt_app, wait_until

EXPECTED = {
    "Small": (["Pedal", "Great", "Swell"], 12),
    "Medium": (["Pedal", "Great", "Swell"], 22),
    "Large": (["Pedal", "Great", "Swell", "Positive"], 36),
}


def test_three_templates_in_size_order():
    loaded = templates.load_templates()
    assert [t.name for t in loaded] == ["Small", "Medium", "Large"]
    for template in loaded:
        keyboards, voices = EXPECTED[template.name]
        assert [k.name for k in template.keyboards] == keyboards
        assert sum(len(k.voices) for k in template.keyboards) == voices


@pytest.mark.parametrize("name", list(EXPECTED))
def test_template_creates_a_synth_profile(tmp_path, name):
    organ = OrganService(tmp_path / "organizer.json")
    template = {t.name: t for t in templates.load_templates()}[name]

    profile_id = organ.create_profile_from_plan(name, template.plan())

    state = organ.state
    assert organ.active_profile_id == profile_id
    assert state.engine_mode == "synth"
    assert [k.name for k in state.keyboards] == EXPECTED[name][0]
    assert state.keyboards[0].keyboard_type == "Pedal"
    assert all(k.device_id == UNASSIGNED_DEVICE for k in state.keyboards)
    assert len(state.voices) == EXPECTED[name][1]
    for keyboard in state.keyboards:
        stops = [(state.voices[i].name, state.voices[i].footage)
                 for i in keyboard.voice_ids]
        assert len(stops) == len(set(stops))
    assert all(v.sample is None for v in state.voices.values())
    assert all(v.anches == (v.voice_type is VoiceType.REED)
               for v in state.voices.values())
    swell_keyboard = next(k for k in state.keyboards if k.name == "Swell")
    assert [s.object_id for s in state.swells] == [swell_keyboard.swell_id]
    assert state.tremolos[swell_keyboard.object_id].rate_hz == 6.0


def test_template_stop_names_are_voiced_by_their_name():
    """Most stops must find a synthesizer name preset, else they all sound alike."""
    plain = []
    for template in templates.load_templates():
        for keyboard in template.keyboards:
            for voice in keyboard.voices:
                footage = footage_value(voice.footage) or Fraction(8)
                if suggest(voice.name, voice.voice_type, footage) is None:
                    plain.append(voice.name)
    assert set(plain) <= {"Bourdon", "Nazard", "Waldflöte", "Superoctave"}


@pytest.mark.parametrize(
    ("existing", "expected"),
    [([], "Small"), (["Small"], "Small 2"), (["small", "Small 2"], "Small 3")],
)
def test_taken_names_get_a_number(existing, expected):
    assert templates.free_name("Small", existing) == expected


# -- the Instrument tab ----------------------------------------------------

def _window(tmp_path):
    from organizer.ui.main_window import MainWindow
    from organizer.ui.theming.settings import UiSettings

    app = qt_app()
    organ = OrganService(tmp_path / "organizer.json")
    midi = MidiService(organ, rtmidi_module=FakeRtMidi(["Keys"]))
    window = MainWindow(organ, midi, ui_settings=UiSettings(tmp_path / "ui.json"))
    window.midi_service.virtual_midi_unavailable.disconnect(
        window._show_virtual_midi_unavailable)
    app.processEvents()
    return window, organ, midi


def _close(window, midi):
    window.close()
    midi.shutdown()
    window.deleteLater()


def test_button_creates_numbered_profiles(tmp_path, monkeypatch):
    from organizer.ui.panels import profiles_panel

    window, organ, midi = _window(tmp_path)
    asked = []
    try:
        monkeypatch.setattr(
            profiles_panel, "ask_item",
            lambda parent, title, label, items, **kw: (asked.append(list(items)),
                                                       (items[0], True))[1])
        monkeypatch.setattr(profiles_panel, "confirm", lambda *a, **k: True)
        button = window.create_from_template_button
        assert button.objectName() == "profile-from-template"
        button.click()
        assert organ.active_profile_name == "Small"
        assert len(asked[0]) == 3 and asked[0][0].startswith("Small")
        button.click()
        assert organ.active_profile_name == "Small 2"
        assert window.profile_selector.currentText() == "Small 2"
    finally:
        _close(window, midi)


def test_declining_keeps_the_current_instrument(tmp_path, monkeypatch):
    from organizer.ui.panels import profiles_panel

    window, organ, midi = _window(tmp_path)
    try:
        organ.create_empty_profile("Mine")
        monkeypatch.setattr(
            profiles_panel, "ask_item",
            lambda parent, title, label, items, **kw: (items[0], True))
        monkeypatch.setattr(profiles_panel, "confirm", lambda *a, **k: False)
        window.create_from_template_button.click()
        assert organ.active_profile_name == "Mine"
        monkeypatch.setattr(
            profiles_panel, "ask_item", lambda *a, **k: ("", False))
        window.create_from_template_button.click()
        assert [p["name"] for p in organ.list_profiles()] == ["Mine"]
    finally:
        _close(window, midi)
