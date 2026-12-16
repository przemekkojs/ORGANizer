"""Foundations for the new engine: stored options and their placeholders."""
import json

import pytest
from PySide6.QtWidgets import QApplication

from organizer.models.engine_options import (
    SELECTABLE_TEMPERAMENTS,
    TEMPERAMENTS,
    effective_engine_mode,
)
from organizer.models.organ_objects import OrganState
from organizer.ui.theming.settings import UiSettings
from organizer.services.midi_service import MidiService  # noqa: E402
from organizer.services.organ_service import OrganService  # noqa: E402
from organizer.ui.main_window import MainWindow  # noqa: E402
from tests.fakes import FakeRtMidi  # noqa: E402
from tests.qt_support import dispose_window  # noqa: E402
from sound.settings import SoundSettings, SoundSettingsStore


def test_default_sound_options_are_not_written():
    data = OrganState().to_dict()
    assert not {"engine_mode", "tuning_a4", "temperament"} & set(data)


def test_sound_options_round_trip():
    state = OrganState(engine_mode="sampler", tuning_a4=432.0,
                       temperament="vallotti")
    loaded = OrganState.from_dict(state.to_dict())
    assert (loaded.engine_mode, loaded.tuning_a4, loaded.temperament) == (
        "sampler", 432.0, "vallotti")


@pytest.mark.parametrize("data", [
    {"engine_mode": "both", "tuning_a4": 1000, "temperament": "x"},
    {"engine_mode": None, "tuning_a4": True, "temperament": 3},
])
def test_invalid_sound_options_fall_back_to_defaults(data):
    state = OrganState.from_dict(data)
    assert (state.engine_mode, state.tuning_a4, state.temperament) == (
        "synth", 440.0, "equal")


def test_sample_bits_round_trip_and_reject(tmp_path):
    store = SoundSettingsStore(tmp_path / "sound-engine.json")
    store.save(SoundSettings(sample_bits=24))
    assert store.load().sample_bits == 24
    store.path.write_text('{"sample_bits": 20}', encoding="utf-8")
    assert store.load().sample_bits == 16


def test_sampler_preferences_round_trip(tmp_path):
    settings = UiSettings(tmp_path / "ui-settings.json")
    assert settings.memory_limit_percent == 75
    assert settings.library_directory == tmp_path / "library"
    settings.save_sampler_preferences(99, str(tmp_path / "samples"))
    loaded = UiSettings(settings.path)
    assert loaded.memory_limit_percent == 95
    assert loaded.library_directory == tmp_path / "samples"


@pytest.fixture
def main_window(tmp_path):
    QApplication.instance() or QApplication([])
    organ = OrganService(tmp_path / "organizer.json")
    midi = MidiService(organ, rtmidi_module=FakeRtMidi(["Device"]))
    window = MainWindow(organ, midi)
    yield window
    dispose_window(window, midi)


def test_placeholders_are_visible_but_disabled(main_window):
    for widget in (main_window.engine_mode, main_window.engine_tuning,
                   main_window.engine_temperament, main_window.engine_sample_bits,
                   main_window.create_from_samples_button,
                   main_window.import_library_button):
        assert not widget.isEnabled()
        assert widget.toolTip()


def test_effective_mode_turns_unselectable_modes_off():
    assert effective_engine_mode("sampler") == "off"
    assert effective_engine_mode("synth") == "synth"
    assert effective_engine_mode("off") == "off"
    assert "original" not in SELECTABLE_TEMPERAMENTS["synth"]
    assert SELECTABLE_TEMPERAMENTS["off"] == TEMPERAMENTS


def test_set_engine_mode_persists_into_the_active_profile(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    profile_id = service.create_profile("P")
    with pytest.raises(ValueError):
        service.set_engine_mode("both")
    service.set_engine_mode("off")
    stored = service.profile_store.load_profile(profile_id)
    assert stored["state"]["engine_mode"] == "off"
    assert OrganService(tmp_path / "organizer.json").state.engine_mode == "off"


def test_set_tuning_validates_and_persists(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    for a4, temperament in ((379.0, "equal"), (481, "equal"), (True, "equal"),
                            (440.0, "x")):
        with pytest.raises(ValueError):
            service.set_tuning(a4, temperament)
    profile_id = service.create_profile("P")
    service.set_tuning(432.0, "vallotti")
    state = service.profile_store.load_profile(profile_id)["state"]
    assert (state["tuning_a4"], state["temperament"]) == (432.0, "vallotti")


def test_profile_version_is_3(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    profile_id = service.create_profile("P")
    directory = service.profile_store.directory
    paths = list(directory.glob("*.json")) + [directory / ".last-used.json"]
    assert len(paths) >= 4
    for path in paths:
        assert json.loads(path.read_text(encoding="utf-8"))["version"] == 3
    for version in (1, 2):
        for path in set(paths):
            data = json.loads(path.read_text(encoding="utf-8"))
            data["version"] = version
            path.write_text(json.dumps(data), encoding="utf-8")
        reloaded = OrganService(tmp_path / "organizer.json")
        assert reloaded.active_profile_id == profile_id
