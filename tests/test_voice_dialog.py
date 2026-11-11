import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication, QCheckBox  # noqa: E402

from organizer.models import Voice, VoiceType  # noqa: E402
from organizer.services.midi_service import MidiService  # noqa: E402
from organizer.services.organ_service import OrganService  # noqa: E402
from organizer.ui.dialogs.voice_dialog import VoiceDialog  # noqa: E402
from organizer.ui.main_window import MainWindow  # noqa: E402
from tests.fakes import FakeRtMidi  # noqa: E402
from tests.qt_support import dispose_window  # noqa: E402


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_dialog_returns_name_type_footage():
    _app()
    dialog = VoiceDialog()
    dialog.name_input.setText("Trompete")
    dialog.type_input.setCurrentIndex(dialog.type_input.findData(VoiceType.REED))
    dialog.footage_input.setText("8")
    assert dialog.get_values() == ("Trompete", VoiceType.REED, "8", False)
    assert dialog.name_input.objectName() == "voice-name"
    assert dialog.type_input.objectName() == "voice-type"
    assert dialog.footage_input.objectName() == "voice-footage"


def test_dialog_rejects_bad_footage_and_empty_name():
    _app()
    dialog = VoiceDialog()
    dialog.name_input.setText("X")
    dialog.footage_input.setText("IV")
    with pytest.raises(ValueError):
        dialog.get_values()
    dialog.footage_input.setText("")
    dialog.name_input.setText(" ")
    with pytest.raises(ValueError):
        dialog.get_values()


def test_edit_dialog_is_prefilled():
    _app()
    voice = Voice(1, "Mixtur", voice_type=VoiceType.MIXTURE, footage="1 1/3")
    dialog = VoiceDialog(voice)
    assert dialog.name_input.text() == "Mixtur"
    assert dialog.type_input.currentData() == VoiceType.MIXTURE
    assert dialog.footage_input.text() == "1 1/3"
    assert dialog.get_values() == ("Mixtur", VoiceType.MIXTURE, "1 1/3", False)


def test_type_items_follow_enum_order():
    _app()
    dialog = VoiceDialog()
    assert [dialog.type_input.itemData(i) for i in range(dialog.type_input.count())] == list(VoiceType)


def test_registers_tab_shows_footage_labels_in_sort_order(tmp_path):
    app = _app()
    organ = OrganService(tmp_path / "organizer.json")
    midi = MidiService(organ, rtmidi_module=FakeRtMidi(["Device", "ORGANizer-Input", "ORGANizer-Output"]))
    window = None
    try:
        organ.create_empty_profile("T")
        great = organ.add_keyboard("Great", "Manual", "great")
        organ.add_voice(great.object_id, "Octave", VoiceType.PRINCIPAL, "4")
        organ.add_voice(great.object_id, "Trompete", VoiceType.REED, "8")
        window = MainWindow(organ, midi)
        window._render_all()
        app.processEvents()
        texts = [
            box.text()
            for box in window.voices_body.itemAt(1).widget().findChildren(QCheckBox)
            if box.text() in {"Trompete 8'", "Octave 4'"}
        ]
        assert texts == ["Trompete 8'", "Octave 4'"]
    finally:
        dispose_window(window, midi)


def test_dialog_anches_checkbox_returns_value_and_shows_stored_value():
    _app()
    dialog = VoiceDialog()
    assert dialog.anches_input.objectName() == "voice-anches"
    assert dialog.anches_input.isChecked() is False
    dialog.name_input.setText("Oboe")
    dialog.anches_input.setChecked(True)
    assert dialog.get_values()[3] is True
    voice = Voice(1, "Oboe", VoiceType.REED, "8", anches=True)
    editing = VoiceDialog(voice)
    assert editing.anches_input.isChecked() is True
    assert editing.get_values()[3] is True
