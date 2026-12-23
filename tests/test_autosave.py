"""Closing the window saves the active profile, whatever was changed."""
from organizer.models.sample_ref import SampleVoiceRef
from organizer.services.midi_service import MidiService
from organizer.services.organ_service import OrganService
from organizer.ui.main_window import MainWindow
from tests.fakes import FakeRtMidi, qt_app


def close_window(organ) -> None:
    window = MainWindow(organ, MidiService(organ, rtmidi_module=FakeRtMidi()))
    window.close()
    window.deleteLater()


def restart(path) -> OrganService:
    return OrganService(path)


def test_closing_the_window_saves_unsaved_instrument_changes(tmp_path):
    qt_app()
    path = tmp_path / "organizer.json"
    organ = OrganService(path)
    organ.create_empty_profile("Mine")
    keyboard = organ.add_keyboard("Great", "Manual", "device")
    voice = organ.add_voice(keyboard.object_id, "Principal")
    sample = SampleVoiceRef("library-voice", "set/principal.voice", cents=3.0)
    organ.set_voice_sample(voice.voice_id, sample)  # saves nothing by itself

    close_window(organ)

    state = restart(path).state
    assert [item.name for item in state.keyboards] == ["Great"]
    assert [item.name for item in state.voices.values()] == ["Principal"]
    assert state.voices[voice.voice_id].sample == sample


def test_a_combination_saved_with_a_new_voice_survives_a_restart(tmp_path):
    qt_app()
    path = tmp_path / "organizer.json"
    organ = OrganService(path)
    organ.create_empty_profile("Mine")
    keyboard = organ.add_keyboard("Great", "Manual", "device")
    organ.add_voice(keyboard.object_id, "Principal")
    organ.save_combination(1)

    close_window(organ)

    again = restart(path)
    assert again._startup_profile_error is None
    assert len(again.state.voices) == 1


def test_closing_without_a_profile_creates_none(tmp_path):
    qt_app()
    path = tmp_path / "organizer.json"
    organ = OrganService(path)

    close_window(organ)

    assert restart(path).active_profile_id is None
    assert not list((tmp_path / "profiles").glob("*/*.json"))
