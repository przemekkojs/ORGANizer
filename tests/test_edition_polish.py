"""How an edition shows what it cannot do: locked voices, silent stops, big templates."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

import edition  # noqa: E402
from organizer.services import templates  # noqa: E402
from organizer.services.midi_service import MidiService  # noqa: E402
from organizer.services.organ_service import OrganService  # noqa: E402
from organizer.services.sound_service import SoundService  # noqa: E402
from organizer.ui.dialogs.message_dialogs import InputDialog  # noqa: E402
from organizer.ui.dialogs.setup_wizard import SetupWizard  # noqa: E402
from organizer.ui.main_window import MainWindow  # noqa: E402
from sound.settings import SoundSettings, SoundSettingsStore  # noqa: E402
from tests.fakes import FakeRtMidi  # noqa: E402
from tests.qt_support import dispose_window  # noqa: E402


def _window(tmp_path, organ):
    QApplication.instance() or QApplication([])
    store = SoundSettingsStore(tmp_path / "sound-engine.json")
    store.save(SoundSettings())
    midi = MidiService(organ, rtmidi_module=FakeRtMidi())
    return MainWindow(
        organ, midi,
        sound_service=SoundService(organ, midi, settings_store=store))


@pytest.fixture
def locked(tmp_path, monkeypatch):
    """Three drawn voices opened where only two fit: the third is locked."""
    organ = OrganService(tmp_path / "organizer.json")
    organ.create_empty_profile("Big")
    keyboard = organ.add_keyboard("Great", "Manual", "great")
    voices = [organ.add_voice(keyboard.object_id, f"Voice {n}") for n in range(3)]
    for voice in voices:
        organ.set_voice_enabled(voice.voice_id, True)
    stage = organ.add_crescendo_stage()
    general = organ.create_general("Tutti")
    organ.save_profile()
    monkeypatch.setattr(edition, "MAX_VOICES", 2)
    organ.load_profile(organ.active_profile_id)
    window = _window(tmp_path, organ)
    yield window, [v.voice_id for v in voices], stage.stage_id, general.general_id
    dispose_window(window)


def test_locked_voice_is_dark_on_the_console(locked):
    window, ids, _stage, _general = locked
    window.tab_widget.setCurrentWidget(window.console_page)
    window._console_refresh()
    open_toggle, = window._console_voice_toggles[ids[0]]
    shut_toggle, = window._console_voice_toggles[ids[2]]
    assert open_toggle.isChecked() and not shut_toggle.isChecked()
    assert not shut_toggle.isEnabled()
    assert window.organ_service.state.voices[ids[2]].enabled is True


def _labels(widget):
    return [label.text() for label in widget.findChildren(QLabel)]


def test_locked_voice_is_marked_in_the_crescendo_matrix(locked):
    window, ids, stage, _general = locked
    window._render_all()
    matrix = window.crescendo_matrix
    assert any("Voice 2" in t and "(Unavailable)" in t for t in _labels(matrix))
    assert matrix.cell(stage, "voice", ids[0]).isEnabled()
    assert not matrix.cell(stage, "voice", ids[2]).isEnabled()


def test_locked_voice_cannot_be_put_in_a_general(locked):
    window, ids, _stage, general = locked
    window._render_all()
    matrix = window.generals_matrix
    assert matrix._cells[(general, "voice", ids[0])].isEnabled()
    assert not matrix._cells[(general, "voice", ids[2])].isEnabled()


@pytest.mark.parametrize("synth", [False, True])
def test_synthesized_voice_without_a_synthesizer(tmp_path, monkeypatch, synth):
    organ = OrganService(tmp_path / "organizer.json")
    organ.create_empty_profile("Mixed")
    keyboard = organ.add_keyboard("Great", "Manual", "great")
    voice = organ.add_voice(keyboard.object_id, "Flute")
    organ.set_engine_mode("sampler")
    organ.set_voice_synthesized(voice.voice_id, True)
    monkeypatch.setattr(edition, "SYNTH", synth)
    window = _window(tmp_path, organ)
    try:
        reason = window.sound_service.voice_silence(voice.voice_id)
        actions = window._voice_menu_actions(organ.state.voices[voice.voice_id])
        assert "Synthesized" in actions  # it can always be switched off
        if synth:
            assert reason is None
        else:
            assert reason == "no-synth"
            marker = window._silent_marker(organ.state.voices[voice.voice_id])
            assert "no synthesizer" in marker.toolTip()
            assert "Parameters..." not in actions
    finally:
        dispose_window(window)


def test_template_too_big_for_the_edition_is_shown_but_disabled(tmp_path, monkeypatch):
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(edition, "MAX_VOICES", 32)
    every = templates.load_templates(include_unavailable=True)
    assert len(every) == 6
    reasons = [t.unavailable_reason for t in every]
    assert reasons[:3] == [None, None, None]
    assert reasons[3] == "needs 59 stops; this edition holds 32"
    assert [t.name for t in templates.load_templates()] == [
        "Positiv organ", "1+P | Chapel", "2+P | German Baroque"]

    dialog = InputDialog("t", "l", None, items=[t.label for t in every], disabled=(3,))
    model = dialog.input.model()
    assert model.item(2).isEnabled() and not model.item(3).isEnabled()
    dialog.deleteLater()
    midi = MidiService(OrganService(tmp_path / "organizer.json"), rtmidi_module=FakeRtMidi())
    wizard = SetupWizard(midi, every)
    assert not wizard.template_combo.model().item(3).isEnabled()
    assert wizard.template_combo.currentData().name == "Positiv organ"
    wizard.deleteLater()
