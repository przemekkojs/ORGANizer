"""Foundations for the new engine: stored options and their placeholders."""
import json

import pytest
from PySide6.QtWidgets import QApplication

from organizer.models.engine_options import (
    SELECTABLE_TEMPERAMENTS,
    TEMPERAMENTS,
    effective_engine_mode,
    read_level,
    read_reverb_id,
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


def test_import_buttons_are_enabled(main_window):
    assert main_window.engine_sample_bits.isEnabled()
    for widget in (main_window.create_from_samples_button,
                   main_window.import_library_button):
        assert widget.isEnabled()
        assert widget.toolTip()


def test_effective_mode_turns_unselectable_modes_off():
    assert effective_engine_mode("sampler") == "sampler"
    assert effective_engine_mode("bogus") == "off"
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


def test_default_reverb_is_not_written():
    data = OrganState().to_dict()
    assert not {"reverb_id", "reverb_dry", "reverb_room", "reverb_width"} & set(data)


def test_reverb_round_trip():
    state = OrganState(reverb_id="builtin:large", reverb_dry=80, reverb_room=50)
    data = state.to_dict()
    assert (data["reverb_id"], data["reverb_dry"], data["reverb_room"]) == (
        "builtin:large", 80, 50)
    loaded = OrganState.from_dict(data)
    assert (loaded.reverb_id, loaded.reverb_dry, loaded.reverb_room) == (
        "builtin:large", 80, 50)


@pytest.mark.parametrize("data", [
    {"reverb_id": "", "reverb_dry": 101, "reverb_room": -1},
    {"reverb_id": 3, "reverb_dry": True, "reverb_room": "x"},
    {"reverb_id": None, "reverb_dry": 50.5, "reverb_room": float("nan")},
])
def test_invalid_reverb_falls_back_to_defaults(data):
    state = OrganState.from_dict(data)
    assert (state.reverb_id, state.reverb_dry, state.reverb_room) == ("none", 100, 35)


def test_read_helpers():
    assert read_reverb_id("library:x") == "library:x"
    assert read_reverb_id(" ") == "none"
    assert read_level(0, 7) == 0 and read_level(100, 7) == 100
    assert read_level(100.0, 7) == 100
    assert read_level(101, 7) == 7 and read_level(True, 7) == 7


def test_set_reverb_validates_and_persists(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    for args in (("", 100, 35), (3, 100, 35), ("none", 101, 35), ("none", 100, -1),
                 ("none", True, 35), ("none", 100, 35.5)):
        with pytest.raises(ValueError):
            service.set_reverb(*args)
    profile_id = service.create_profile("P")
    service.set_reverb("builtin:small", 90, 20)
    state = service.profile_store.load_profile(profile_id)["state"]
    assert (state["reverb_id"], state["reverb_dry"], state["reverb_room"]) == (
        "builtin:small", 90, 20)
    saves = []
    service.profile_store.save_profile = lambda *a, **k: saves.append(a)
    service.set_reverb("builtin:small", 90, 20)  # unchanged: no write
    assert saves == []


def test_profile_version_is_6(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    profile_id = service.create_profile("P")
    directory = service.profile_store.directory
    paths = list(directory.glob("*.json")) + [directory / ".last-used.json"]
    assert len(paths) >= 4
    for path in paths:
        assert json.loads(path.read_text(encoding="utf-8"))["version"] == 20
    for version in (1, 2, 3):
        for path in set(paths):
            data = json.loads(path.read_text(encoding="utf-8"))
            data["version"] = version
            path.write_text(json.dumps(data), encoding="utf-8")
        reloaded = OrganService(tmp_path / "organizer.json")
        assert reloaded.active_profile_id == profile_id


def test_reverb_width_round_trips_and_defaults():
    assert OrganState().reverb_width == 140
    assert "reverb_width" not in OrganState(reverb_width=140).to_dict()
    data = OrganState(reverb_width=60).to_dict()
    assert data["reverb_width"] == 60
    assert OrganState.from_dict(data).reverb_width == 60
    for bad in (201, -1, True, "x", 50.5):
        data["reverb_width"] = bad
        assert OrganState.from_dict(data).reverb_width == 140
