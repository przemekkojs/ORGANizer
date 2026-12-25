"""Voice parameters, Fit and synthesized voices follow the edition."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QWidget  # noqa: E402

import edition  # noqa: E402
from organizer.models import Voice  # noqa: E402
from organizer.services.midi_service import MidiService  # noqa: E402
from organizer.services.organ_service import OrganService  # noqa: E402
from organizer.services.sound_service import _voice_message  # noqa: E402
from organizer.ui.main_window import MainWindow  # noqa: E402
from sound.protocol import VoiceAdded  # noqa: E402
from sound.synth.fit_data import FIT_KNOTS  # noqa: E402
from sound.synth.presets import effective_params  # noqa: E402
from tests.blocked_imports import run  # noqa: E402
from tests.fakes import FakeRtMidi  # noqa: E402
from tests.qt_support import dispose_window  # noqa: E402

CORRECTION = tuple((1.0,) * 32 for _ in FIT_KNOTS)


def _sent(voice):
    message = _voice_message(VoiceAdded, voice)
    return dict(message.synth), message.correction


def _fitted() -> Voice:
    from organizer.models.synth_fit import VoiceFit

    return Voice(1, "Principal", synth={"brightness": 0.5, "volume": 3.0},
                 fit=VoiceFit(CORRECTION, {"brightness": 0.9}, "Recorded"))


def test_locked_parameters_are_not_sent(monkeypatch):
    voice = Voice(1, "Principal", synth={"brightness": 0.9})
    preset = effective_params("Principal", "principal", None, {})
    assert _sent(voice)[0] != preset
    monkeypatch.setattr(edition, "VOICE_PARAMS", False)
    monkeypatch.setattr(edition, "FIT", False)
    assert _sent(voice)[0] == preset
    assert voice.synth == {"brightness": 0.9}


def test_locked_fit_is_not_sent(monkeypatch):
    voice = _fitted()
    assert _sent(voice)[1] == CORRECTION
    monkeypatch.setattr(edition, "FIT", False)
    synth, correction = _sent(voice)
    assert correction == ()
    assert synth == effective_params("Principal", "principal", None, {"brightness": 0.9})
    assert voice.fit is not None and voice.synth["volume"] == 3.0


def test_nothing_is_built_for_a_synthesizer_that_is_not_there(monkeypatch):
    monkeypatch.setattr(edition, "SYNTH", False)
    monkeypatch.setattr(edition, "VOICE_PARAMS", False)
    monkeypatch.setattr(edition, "FIT", False)
    assert _sent(_fitted()) == ({}, ())


def _window(tmp_path, mode="synth"):
    QApplication.instance() or QApplication([])
    organ = OrganService(tmp_path / "organizer.json")
    organ.create_empty_profile("P")
    organ.set_engine_mode(mode)
    midi = MidiService(organ, rtmidi_module=FakeRtMidi(
        ["ORGANizer-Input", "ORGANizer-Output"]))
    window = MainWindow(organ, midi, device_lister=lambda: [])
    window._message_timer.stop()
    return window, midi


@pytest.mark.parametrize("mode, off, synthesized, expected", [
    ("synth", (), False, ["Assign MIDI...", "Parameters..."]),
    ("synth", ("VOICE_PARAMS", "FIT"), False, ["Assign MIDI..."]),
    ("sampler", (), False, ["Assign MIDI...", "Synthesized", "Sample voice...", "Noise role"]),
    ("sampler", (), True, ["Assign MIDI...", "Synthesized", "Parameters...",
                           "Match to sample set..."]),
    ("sampler", ("FIT",), True, ["Assign MIDI...", "Synthesized", "Parameters..."]),
    ("sampler", ("VOICE_PARAMS", "FIT"), True, ["Assign MIDI...", "Synthesized"]),
    ("sampler", ("SYNTH", "VOICE_PARAMS", "FIT"), False,
     ["Assign MIDI...", "Sample voice...", "Noise role"]),
    ("sampler", ("SYNTH", "VOICE_PARAMS", "FIT"), True, ["Assign MIDI...", "Synthesized"]),
])
def test_menu_items_per_capability(monkeypatch, tmp_path, mode, off, synthesized, expected):
    window, midi = _window(tmp_path, mode)
    try:
        for name in off:
            monkeypatch.setattr(edition, name, False)
        voice = Voice(1, "Principal", synthesized=synthesized)
        assert window._voice_menu_actions(voice) == expected
    finally:
        dispose_window(window, midi)


@pytest.mark.parametrize("fit_on, has_button", [(True, True), (False, False)])
def test_fit_button_needs_fit(monkeypatch, tmp_path, fit_on, has_button):
    from organizer.ui.panels import voices_panel

    window, midi = _window(tmp_path)
    try:
        monkeypatch.setattr(edition, "FIT", fit_on)
        seen = {}

        class Dialog:
            def __init__(self, voice=None, parent=None, **fit):
                seen.update(fit)

            def exec(self):
                return 0

        monkeypatch.setattr(voices_panel, "VoiceDialog", Dialog)
        window._edit_voice(Voice(1, "Principal"))
        assert ("fit_action" in seen) is has_button
    finally:
        dispose_window(window, midi)


@pytest.mark.parametrize("off, mode, text", [
    ("SYNTH", "synth", "This edition has no synthesizer."),
    ("SAMPLER", "sampler", "This edition has no sampler."),
])
def test_app_without_a_mode_shows_why_it_is_silent(monkeypatch, tmp_path, off, mode, text):
    window, midi = _window(tmp_path, mode)
    try:
        monkeypatch.setattr(edition, off, False)
        window.close()
        organ = window.organ_service
        dispose_window(window, midi)
        midi = MidiService(organ, rtmidi_module=FakeRtMidi(
            ["ORGANizer-Input", "ORGANizer-Output"]))
        window = MainWindow(organ, midi, device_lister=lambda: [])
        window._message_timer.stop()
        window._render_all()
        window._render_engine()
        assert window.findChild(QLabel, "engine-status").text() == text
        combo = window.findChild(QComboBox, "engine-mode")
        listed = [combo.itemData(i) for i in range(combo.count())]
        assert mode not in listed and "off" in listed
        assert combo.currentIndex() == -1
        assert organ.state.engine_mode == mode
    finally:
        dispose_window(window, midi)


def test_parameter_dialogs_are_not_imported_until_used():
    run("""
    import os
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    import organizer.ui.main_window
    """, ["organizer.ui.dialogs.synth_params_dialog", "organizer.ui.dialogs.fit_dialog",
          "organizer.ui.dialogs.match_character_dialog", "organizer.services.fit_session",
          "organizer.services.character_match", "sound.fit"],
        VOICE_PARAMS=False, FIT=False)


def test_without_fit_the_parameters_edit_what_is_heard(tmp_path, monkeypatch):
    from organizer.ui.dialogs.synth_params_dialog import SynthParamsDialog

    window, _midi = _window(tmp_path)
    try:
        organ = window.organ_service
        keyboard = organ.add_keyboard("Great", "Manual", "")
        voice = organ.add_voice(keyboard.object_id, "Principal")
        organ.set_voice_synth(voice.voice_id, {"brightness": 0.9})
        organ.apply_voice_fit(voice.voice_id, CORRECTION, {"volume_db": 3.0}, "Recorded")
        stored = dict(voice.synth)
        monkeypatch.setattr(edition, "FIT", False)
        dialog = SynthParamsDialog(voice, organ, window.sound_service, window)
        slider = dialog.findChild(QWidget, "synth-brightness")
        assert slider.value() == 90  # what plays: the sliders from before the fit
        assert dialog.findChild(QLabel, "synth-fitted").isHidden()
        assert dialog.reset_button.isEnabled()
        slider.setValue(10)
        assert _sent(voice)[0]["brightness"] == pytest.approx(0.1)
        assert voice.synth == stored and voice.fit.correction == CORRECTION
        dialog.close()
    finally:
        dispose_window(window)
