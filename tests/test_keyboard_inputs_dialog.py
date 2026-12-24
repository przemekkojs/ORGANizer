"""The Inputs dialog and the card button."""
import pytest
from PySide6.QtWidgets import QLabel, QPushButton

from midi.device import MidiDeviceInfo
from organizer.models import KeyboardInput
from organizer.services.midi_service import MidiService
from organizer.services.organ_service import OrganService
from organizer.ui.dialogs.keyboard_inputs_dialog import KeyboardInputsDialog
from organizer.ui.main_window import MainWindow
from organizer.ui.theming.settings import UiSettings
from tests.fakes import FakeRtMidi, qt_app
from tests.qt_support import dispose_window


@pytest.fixture
def window(tmp_path):
    qt_app()
    organ = OrganService(tmp_path / "organizer.json")
    midi = MidiService(organ, rtmidi_module=FakeRtMidi(["Keys", "Pads"]))
    made = MainWindow(organ, midi, ui_settings=UiSettings(tmp_path / "ui.json"))
    for name in ("Keys", "Pads"):
        midi._infos[name] = MidiDeviceInfo(
            device_id=name, name=name, input_name=name, output_name=None,
            input_port=None, output_port=None)
    yield made
    dispose_window(made, midi)


def open_dialog(window, **inputs):
    organ = window.organ_service
    keyboard = organ.add_keyboard("Great", "Manual", "Keys")
    return keyboard, KeyboardInputsDialog(
        keyboard, organ, window.midi_service, window)


def test_add_and_remove_a_row(window):
    _, dialog = open_dialog(window)
    assert dialog.result_inputs() == [KeyboardInput("Keys")]
    dialog.add_button_row.click()
    assert len(dialog.rows) == 2 and not dialog.ok_button.isEnabled()
    dialog.rows[1].device.setCurrentIndex(dialog.rows[1].device.findData("Pads"))
    dialog.rows[1].transpose.setValue(12)
    assert dialog.ok_button.isEnabled()
    assert dialog.result_inputs() == [
        KeyboardInput("Keys"), KeyboardInput("Pads", transpose=12)]
    dialog.rows[0].remove.click()
    assert dialog.result_inputs() == [KeyboardInput("Pads", transpose=12)]
    dialog.rows[0].remove.click()
    assert not dialog.ok_button.isEnabled()
    dialog.reject()


def test_low_above_high_disables_ok(window):
    _, dialog = open_dialog(window)
    dialog.rows[0].low.setValue(61)
    dialog.rows[0].high.setValue(60)
    assert not dialog.ok_button.isEnabled()
    dialog.rows[0].high.setValue(61)
    assert dialog.ok_button.isEnabled()
    dialog.reject()


def test_learn_fills_device_channel_and_range(window, monkeypatch):
    midi = window.midi_service
    scans = []

    def scan_for_note():
        scans.append(True)
        return True

    monkeypatch.setattr(midi, "scan_for_note", scan_for_note)
    _, dialog = open_dialog(window)
    row = dialog.rows[0]
    row.learn.click()

    def press(name, message):
        midi.scan_result.emit("note scan", midi._infos[name], message)

    press("Pads", [0x92, 70, 100])
    press("Keys", [0x90, 1, 100])  # another device: not this row's range
    press("Pads", [0x92, 96, 100])  # highest first: the order is put right
    press("Pads", [0x92, 36, 100])
    assert dialog.result_inputs() == [KeyboardInput("Pads", 3, 36, 96)]
    assert len(scans) == 4 and row.learn.text() == "Learn"
    dialog.reject()


def test_learn_can_be_cancelled(window, monkeypatch):
    midi = window.midi_service
    cancelled = []
    monkeypatch.setattr(midi, "scan_for_note", lambda: True)
    monkeypatch.setattr(
        midi, "cancel_automatic_scan", lambda: cancelled.append(True))
    _, dialog = open_dialog(window)
    dialog.rows[0].learn.click()
    dialog.rows[0].learn.click()
    assert cancelled == [True]
    midi.scan_result.emit("note scan", midi._infos["Pads"], [0x90, 60, 1])
    assert dialog.result_inputs() == [KeyboardInput("Keys")]
    dialog.reject()


def test_a_removed_device_stays_in_its_row(window):
    organ = window.organ_service
    keyboard = organ.add_keyboard("Great", "Manual", "Keys")
    inputs = [KeyboardInput("Gone", 2, 10, 20, -1)]
    organ.set_keyboard_inputs(keyboard.object_id, inputs)
    dialog = KeyboardInputsDialog(keyboard, organ, window.midi_service, window)
    assert dialog.result_inputs() == inputs
    dialog.reject()


def test_note_scan_reports_a_key_press_only(window):
    from organizer.services.midi_components.helpers import matches_scan

    assert matches_scan([0x90, 60, 1], "note on") == [0x90, 60, 1]
    assert matches_scan([0x80, 60, 0], "note on") is None
    assert matches_scan([0x90, 60, 0], "note on") is None


def test_card_shows_the_inputs_and_applies_the_dialog(window, monkeypatch):
    from organizer.ui.panels import keyboards_panel

    organ = window.organ_service
    keyboard = organ.add_keyboard("Great", "Manual", "Keys")
    inputs = [KeyboardInput("Keys", high=59), KeyboardInput("Pads")]

    class Accepted:
        def __init__(self, *args, **kwargs):
            pass

        def exec(self):
            return 1

        def result_inputs(self):
            return inputs

    monkeypatch.setattr(keyboards_panel, "KeyboardInputsDialog", Accepted)
    window.tab_widget.setCurrentIndex(1)  # Keyboards
    window._render_all()
    window.findChild(QPushButton, "keyboard-inputs").click()
    window.midi_service._pool.waitForDone(5000)
    assert keyboard.inputs == inputs
    labels = [w.text() for w in window.findChildren(QLabel, "keyboard-inputs-count")]
    assert "2 inputs" in labels
