"""Register context menu and the live Parameters dialog."""
import dataclasses
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QLabel, QLineEdit,  # noqa: E402
                               QPushButton, QSlider)  # noqa: E402

from organizer.models.voice_types import VoiceType  # noqa: E402
from organizer.services.midi_service import MidiService  # noqa: E402
from organizer.services.organ_service import OrganService  # noqa: E402
from organizer.ui.dialogs.synth_params_dialog import SynthParamsDialog  # noqa: E402
from organizer.ui.main_window import MainWindow  # noqa: E402
from tests.fakes import FakeRtMidi  # noqa: E402
from tests.qt_support import dispose_window  # noqa: E402


@pytest.fixture
def env(tmp_path):
    QApplication.instance() or QApplication([])
    organ = OrganService(tmp_path / "organizer.json")
    midi = MidiService(
        organ, rtmidi_module=FakeRtMidi(["Device", "ORGANizer-Input", "ORGANizer-Output"]))
    organ.create_empty_profile("Synth")
    keyboard = organ.add_keyboard("Great", "Manual", "great")
    voice = organ.add_voice(keyboard.object_id, "Principal", VoiceType.PRINCIPAL, "8")
    mixture = organ.add_voice(keyboard.object_id, "Mixtur", VoiceType.MIXTURE, "2")
    window = MainWindow(organ, midi)
    window._message_timer.stop()
    sends = []
    window.sound_service.sync_structure = lambda: sends.append(dict(voice.synth))
    yield window, organ, voice, mixture, sends
    dispose_window(window, midi)


def _slider(dialog, name):
    return dialog.findChild(QSlider, name)


def test_context_menu_offers_parameters_only_in_synth_mode(env):
    window, organ, voice, *_ = env
    window.organ_service.state.engine_mode = "off"
    assert window._voice_menu_actions(voice) == ["Assign MIDI..."]
    window.organ_service.state.engine_mode = "synth"
    assert window._voice_menu_actions(voice) == ["Assign MIDI...", "Parameters..."]


def test_dialog_shows_stored_values(env):
    window, organ, voice, *_ = env
    organ.set_voice_synth(voice.voice_id, {"brightness": 0.8, "volume_db": -6.0})
    dialog = SynthParamsDialog(voice, organ, window.sound_service, window)
    assert _slider(dialog, "synth-brightness").value() == 80
    assert _slider(dialog, "synth-volume").value() == -12
    assert _slider(dialog, "synth-aggression").value() == 50


def test_slider_drag_sends_live_changes(env):
    window, organ, voice, _m, sends = env
    dialog = SynthParamsDialog(voice, organ, window.sound_service, window)
    _slider(dialog, "synth-brightness").setValue(60)
    _slider(dialog, "synth-brightness").setValue(70)
    assert sends == [{"brightness": 0.6}, {"brightness": 0.7}]
    assert voice.synth == {"brightness": 0.7}


def test_reset_to_defaults_clears_the_params(env):
    window, organ, voice, *_ = env
    organ.set_voice_synth(voice.voice_id, {"brightness": 0.8})
    dialog = SynthParamsDialog(voice, organ, window.sound_service, window)
    dialog.findChild(QPushButton, "synth-reset").click()
    assert voice.synth == {}
    assert _slider(dialog, "synth-brightness").value() == 50


def test_revert_restores_the_opening_values(env):
    window, organ, voice, *_ = env
    organ.set_voice_synth(voice.voice_id, {"width": 0.2})
    dialog = SynthParamsDialog(voice, organ, window.sound_service, window)
    _slider(dialog, "synth-width").setValue(90)
    _slider(dialog, "synth-noise").setValue(10)
    assert voice.synth["width"] == 0.9
    dialog.findChild(QPushButton, "synth-revert").click()
    assert voice.synth == {"width": 0.2}


def test_ranks_only_for_mixtures(env):
    window, organ, voice, mixture, sends = env
    plain = SynthParamsDialog(voice, organ, window.sound_service, window)
    assert plain.findChild(QComboBox, "rank-type-0") is None
    organ.update_voice(mixture.voice_id, name="Cornett")
    dialog = SynthParamsDialog(mixture, organ, window.sound_service, window)

    def rows():
        return [(dialog.findChild(QComboBox, f"rank-type-{i}").currentData(),
                 dialog.findChild(QLineEdit, f"rank-footage-{i}").text())
                for i in range(10)
                if dialog.findChild(QComboBox, f"rank-type-{i}") is not None]

    assert len(rows()) == 5 and mixture.ranks == ()
    assert not dialog.findChild(QCheckBox, "rank-repeats").isChecked()
    dialog.findChild(QPushButton, "rank-remove-0").click()
    assert len(mixture.ranks) == 4 and rows() == list(mixture.ranks)
    footage = dialog.findChild(QLineEdit, "rank-footage-0")
    footage.setText("abc")
    footage.editingFinished.emit()
    assert footage.text() == "4" and mixture.ranks[0] == ("principal", "4")
    dialog.findChild(QCheckBox, "rank-repeats").setChecked(True)
    assert mixture.repeats is True
    dialog.findChild(QPushButton, "rank-reset").click()
    assert mixture.ranks == () and mixture.repeats is None and len(rows()) == 5


def test_advanced_section_is_hidden_until_toggled(env):
    window, organ, voice, *_ = env
    dialog = SynthParamsDialog(voice, organ, window.sound_service, window)
    assert dialog.advanced.isHidden()
    dialog.findChild(QPushButton, "synth-advanced").click()
    assert not dialog.advanced.isHidden()


def test_one_dialog_per_voice(env):
    window, organ, voice, *_ = env
    window._open_synth_params(voice)
    window._open_synth_params(voice)
    assert len(window._synth_dialogs) == 1


def test_dialog_closes_when_the_voice_is_removed(env):
    window, organ, voice, mixture, _ = env
    window._open_synth_params(voice)
    dialog = window._synth_dialogs[voice.voice_id]
    keyboard = organ.state.keyboards[0]
    organ.remove_voice(keyboard.object_id, voice.voice_id)
    window._refresh()
    assert voice.voice_id not in window._synth_dialogs
    assert not dialog.isVisible()


def _named(env, name):
    window, organ, voice, *_ = env
    voice.name = name
    return window, organ, voice, SynthParamsDialog(voice, organ, window.sound_service, window)


def test_dialog_shows_the_name_preset_and_stores_nothing(env):
    window, organ, voice, dialog = _named(env, "Dulzian")
    assert _slider(dialog, "synth-brightness").value() == 20
    assert _slider(dialog, "synth-volume").value() == -10
    assert _slider(dialog, "synth-nasal").value() == 70
    dialog.close()
    assert voice.synth == {}


def test_only_the_touched_parameter_is_stored(env):
    window, organ, voice, dialog = _named(env, "Dulzian")
    _slider(dialog, "synth-volume").setValue(-4)
    assert voice.synth == {"volume_db": -2.0}
    _slider(dialog, "synth-brightness").setValue(50)
    assert voice.synth == {"volume_db": -2.0, "brightness": 0.5}


def test_reset_returns_to_the_suggestion(env):
    window, organ, voice, dialog = _named(env, "Dulzian")
    _slider(dialog, "synth-brightness").setValue(80)
    button = dialog.findChild(QPushButton, "synth-reset")
    assert button.text() == "Reset to suggestion"
    button.click()
    assert voice.synth == {}
    assert _slider(dialog, "synth-brightness").value() == 20


def test_dialog_names_the_matched_family(env):
    window, organ, voice, dialog = _named(env, "Principal major")
    assert dialog.findChild(QLabel, "synth-from-name").text() == "From name: Principal, major"
    _w, _o, _v, plain = _named(env, "Głos")
    assert plain.findChild(QLabel, "synth-from-name").isHidden()


def test_an_edit_goes_to_the_current_voice_after_the_state_is_replaced(env):
    window, organ, voice, *_ = env
    dialog = SynthParamsDialog(voice, organ, window.sound_service, window)
    current = dataclasses.replace(voice, synth={"brightness": 0.8})
    organ.state.voices[voice.voice_id] = current
    _slider(dialog, "synth-volume").setValue(-4)
    assert current.synth == {"brightness": 0.8, "volume_db": -2.0}


def test_dialog_of_a_replaced_voice_is_closed(env):
    window, organ, voice, *_ = env
    window._open_synth_params(voice)
    organ.state.voices[voice.voice_id] = dataclasses.replace(voice)
    window._close_stale_synth_dialogs()
    assert voice.voice_id not in window._synth_dialogs


def test_dialog_shows_the_fit_and_reloads(env):
    window, organ, voice, *_ = env
    dialog = SynthParamsDialog(voice, organ, window.sound_service, window)
    label = dialog.findChild(QLabel, "synth-fitted")
    assert label.isHidden()
    organ.apply_voice_fit(voice.voice_id, tuple((0.0,) * 32 for _ in range(6)),
                          {"volume_db": -6.0, "noise": 0.2, "attack": 1.0}, "Lib 8'")
    dialog.reload()
    assert not label.isHidden() and label.text() == "Fitted to Lib 8'"
    assert _slider(dialog, "synth-volume").value() == -12
    dialog.revert_button.click()  # reverts to the values after the fit
    assert voice.synth["volume_db"] == -6.0


def test_reset_is_not_offered_on_a_fitted_voice(env):
    """Reset would drop the measured volume (up to 18 dB louder) and keep the correction."""
    window, organ, voice, *_ = env
    dialog = SynthParamsDialog(voice, organ, window.sound_service, window)
    organ.apply_voice_fit(voice.voice_id, tuple((0.0,) * 32 for _ in range(6)),
                          {"volume_db": -18.0, "noise": 0.2, "attack": 1.0}, "Lib 8'")
    dialog.reload()
    assert not dialog.reset_button.isEnabled()
    dialog.reset_button.click()
    assert voice.synth["volume_db"] == -18.0
    organ.remove_voice_fit(voice.voice_id)
    dialog.reload()
    assert dialog.reset_button.isEnabled()
