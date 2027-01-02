"""The Harmonizer tab, its Console buttons and the End of phrase piston."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QCheckBox, QComboBox, QLabel, QPushButton, QWidget  # noqa: E402

from harmonizer.session import Harmonizer  # noqa: E402
from organizer.models import midi_control_id  # noqa: E402
from organizer.services.midi_service import MidiService  # noqa: E402
from organizer.services.organ_service import OrganService  # noqa: E402
from organizer.ui.main_window import MainWindow  # noqa: E402
from tests.fakes import FakeRtMidi, qt_app  # noqa: E402
from tests.qt_support import dispose_window  # noqa: E402

PHRASE = midi_control_id("harmonizer", "phrase")


@pytest.fixture
def env(tmp_path):
    qt_app()
    organ = OrganService(tmp_path / "organizer.json")
    midi = MidiService(organ, rtmidi_module=FakeRtMidi(
        ["Keys", "Pads", "ORGANizer-Input", "ORGANizer-Output"]))
    organ.create_empty_profile("T")
    window = MainWindow(organ, midi)
    window._render_all()
    yield window, organ, midi
    dispose_window(window, midi)


def _w(window, kind, name):
    widget = window.findChild(kind, name)
    assert widget is not None, name
    return widget


def _keyboards(window, organ):
    made = [organ.add_keyboard("II", "Manual", "Keys"),
            organ.add_keyboard("I", "Manual", "Pads"),
            organ.add_keyboard("Ped", "Pedal", "")]
    window._render_all()
    return made


def _choose(window, organ):
    made = _keyboards(window, organ)
    for name, keyboard in zip(("solo", "chords", "bass"), made):
        combo = _w(window, QComboBox, f"harmonizer-{name}")
        combo.setCurrentIndex(combo.findData(keyboard.object_id))
    return made


def test_tab_and_combos_write_the_settings(env):
    window, organ, _midi = env
    titles = [window.tab_widget.tabText(i) for i in range(window.tab_widget.count())]
    assert "Harmonizer" in titles
    enabled = _w(window, QCheckBox, "harmonizer-enabled")
    assert not enabled.isEnabled()
    assert _w(window, QLabel, "harmonizer-problem").text() == "Choose three keyboards"
    solo, chords, bass = _choose(window, organ)
    settings = organ.state.harmonizer
    assert (settings.solo, settings.chords, settings.bass) == (
        solo.object_id, chords.object_id, bass.object_id)
    assert enabled.isEnabled()
    _w(window, QComboBox, "harmonizer-key").setCurrentIndex(7)
    _w(window, QComboBox, "harmonizer-mode").setCurrentIndex(1)
    assert (organ.state.harmonizer.tonic, organ.state.harmonizer.mode) == (7, "minor")


def test_tab_and_console_switches_stay_in_step(env):
    window, organ, midi = env
    _choose(window, organ)
    window.tab_widget.setCurrentWidget(window.console_page)
    console = _w(window, QPushButton, "console-harmonizer")
    console.click()
    assert midi.accompaniment.enabled
    assert _w(window, QCheckBox, "harmonizer-enabled").isChecked()
    _w(window, QCheckBox, "harmonizer-enabled").setChecked(False)
    assert not midi.accompaniment.enabled and not console.isChecked()


def test_removing_a_chosen_keyboard_switches_it_off(env):
    window, organ, midi = env
    _solo, chords, _bass = _choose(window, organ)
    _w(window, QCheckBox, "harmonizer-enabled").setChecked(True)
    assert midi.accompaniment.enabled
    organ.remove_keyboard(chords.object_id)
    window._refresh_non_ui()
    assert not midi.accompaniment.enabled
    assert _w(window, QLabel, "harmonizer-problem").text() == "Choose three keyboards"


def test_end_of_phrase_button_and_piston(env, monkeypatch):
    window, organ, midi = env
    _choose(window, organ)
    _w(window, QCheckBox, "harmonizer-enabled").setChecked(True)
    called = []
    monkeypatch.setattr(Harmonizer, "end_phrase", lambda self: called.append(1))
    _w(window, QPushButton, "harmonizer-phrase").click()
    assert called == [1]
    assert PHRASE in organ.midi_control_ids()
    window._assignment_message_received("", [], True, [PHRASE])
    window._assignment_message_received("", [], False, [PHRASE])
    assert called == [1, 1]


def test_console_row_shows_only_when_set_up(env):
    window, organ, _midi = env
    window.show()
    window.tab_widget.setCurrentWidget(window.console_page)
    assert _w(window, QWidget, "console-harmonizer-row").isHidden()
    window.tab_widget.setCurrentIndex(0)
    _choose(window, organ)
    window.tab_widget.setCurrentWidget(window.console_page)
    assert _w(window, QWidget, "console-harmonizer-row").isVisible()


def test_an_edition_without_it_has_no_tab_and_no_buttons(tmp_path, monkeypatch):
    import edition

    monkeypatch.setattr(edition, "HARMONIZER", False)
    qt_app()
    organ = OrganService(tmp_path / "organizer.json")
    midi = MidiService(organ, rtmidi_module=FakeRtMidi(["Keys"]))
    organ.create_empty_profile("T")
    window = MainWindow(organ, midi)
    try:
        window._render_all()
        window.tab_widget.setCurrentWidget(window.console_page)
        titles = [window.tab_widget.tabText(i) for i in range(window.tab_widget.count())]
        assert "Harmonizer" not in titles
        assert window.findChild(QPushButton, "console-harmonizer") is None
        assert PHRASE in organ.midi_control_ids()   # an assignment is kept
        organ.set_harmonizer(solo="kept")
        assert organ.state.to_dict()["harmonizer"]["solo"] == "kept"
    finally:
        dispose_window(window, midi)


def test_console_row_is_never_a_window_of_its_own(env):
    window, organ, _midi = env
    _choose(window, organ)
    row = window._console_build_harmonizer()
    assert not row.isVisible()
    row.deleteLater()
