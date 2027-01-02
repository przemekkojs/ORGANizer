"""The ready synth instruments and creating profiles from them."""

import pytest

from organizer.models import UNASSIGNED_DEVICE, VoiceType
from organizer.services import templates
from organizer.services.midi_service import MidiService
from organizer.services.organ_service import OrganService
from sound.core import parse_footage
from tests.fakes import FakeRtMidi, qt_app, wait_until

# name: keyboards, stops
EXPECTED = {
    "Positiv organ": (["Manual"], 6),
    "1+P | Chapel": (["Pedal", "Manual"], 7),
    "2+P | German Baroque": (["Pedal", "Hauptwerk", "Oberwerk"], 26),
    "2+P | Symphonic": (["Pedal", "I", "II"], 59),
    "3+P | German Baroque": (["Pedal", "Rückpositiv", "Hauptwerk", "Oberwerk"], 53),
    "3+P | Symphonic": (["Pedal", "I", "II", "III"], 90),
}


def test_instruments_in_order():
    loaded = templates.load_templates()
    assert [t.name for t in loaded] == list(EXPECTED)
    for template in loaded:
        keyboards, voices = EXPECTED[template.name]
        assert [k.name for k in template.keyboards] == keyboards
        assert template.voice_count == voices


def test_summary_counts_the_keyboards_there_are():
    summaries = {t.name: t.summary for t in templates.load_templates()}
    assert summaries["Positiv organ"] == "Positiv organ: 1 manual, 6 stops"
    assert summaries["1+P | Chapel"] == "1+P | Chapel: 1 manual and pedal, 7 stops"


def _create(tmp_path, name):
    organ = OrganService(tmp_path / "organizer.json")
    template = {t.name: t for t in templates.load_templates()}[name]
    profile_id = organ.create_profile_from_plan(name, template.plan())
    assert organ.active_profile_id == profile_id
    return organ


@pytest.mark.parametrize("name", list(EXPECTED))
def test_instrument_creates_a_locked_synth_profile(tmp_path, name):
    state = _create(tmp_path, name).state
    keyboards, voices = EXPECTED[name]
    assert state.locked and state.engine_mode == "synth"
    assert [k.name for k in state.keyboards] == keyboards
    assert len(state.voices) == voices
    assert all(k.device_id == UNASSIGNED_DEVICE for k in state.keyboards)
    assert all(parse_footage(v.footage) for v in state.voices.values())
    assert all(v.sample is None for v in state.voices.values())
    assert all(v.anches == (v.voice_type is VoiceType.REED)
               for v in state.voices.values())
    assert state.floating_enabled == (name == "3+P | Symphonic")
    assert state.reverb_id.startswith("builtin:")
    assert any(v.width for v in state.voices.values())
    assert all(k.key_low == 36 and k.key_high for k in state.keyboards)
    symphonic = "Symphonic" in name
    swells = [k.name for k in state.keyboards if k.swell_id]
    assert swells == ({"2+P | Symphonic": ["II"],
                       "3+P | Symphonic": ["II", "III"]}.get(name, []))
    assert all(s.swell_depth_db == 24 and s.device_id == UNASSIGNED_DEVICE
               for s in state.swells)
    assert (state.temperament == "equal") == (symphonic or "Chapel" in name)
    assert OrganService(tmp_path / "organizer.json").state.locked


def test_positiv_is_split_with_a_short_octave(tmp_path):
    state = _create(tmp_path, "Positiv organ").state
    (keyboard,) = state.keyboards
    assert (keyboard.split_enabled, keyboard.split_key) == (True, 61)
    assert keyboard.short_octave and keyboard.key_high == 84
    ranges = [keyboard.voice_ranges[i] for i in keyboard.voice_ids]
    assert ranges == ["bass", "discant"] * 3


def test_german_baroque_places_its_manuals(tmp_path):
    state = _create(tmp_path, "3+P | German Baroque").state
    by_name = {k.name: k for k in state.keyboards}
    assert [by_name[n].manual_rank
            for n in ("Rückpositiv", "Hauptwerk", "Oberwerk")] == [1, 2, 3]
    assert by_name["Rückpositiv"].position_depth == "positiv"
    assert by_name["Oberwerk"].position_height == "top"
    assert all(k.no_cis for k in state.keyboards)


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
        assert organ.active_profile_name == "Positiv organ"
        assert len(asked[0]) == 6 and asked[0][0].startswith("Positiv organ")
        button.click()
        assert organ.active_profile_name == "Positiv organ 2"
        assert window.profile_selector.currentText() == "Positiv organ 2"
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
