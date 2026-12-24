"""Assigning a keyboard to a busy logical channel: warn, then Force."""
import pytest
from PySide6.QtWidgets import QDialog

from midi.device import MidiDeviceInfo
from organizer.models import UNASSIGNED_DEVICE
from organizer.services.midi_service import MidiService
from organizer.services.organ_service import OrganService
from organizer.ui.main_window import MainWindow
from organizer.ui.panels import keyboards_panel
from organizer.ui.theming.settings import UiSettings
from tests.fakes import FakeRtMidi, qt_app
from tests.qt_support import dispose_window


@pytest.fixture
def window(tmp_path):
    qt_app()
    organ = OrganService(tmp_path / "organizer.json")
    midi = MidiService(organ, rtmidi_module=FakeRtMidi(["Keys"]))
    made = MainWindow(organ, midi, ui_settings=UiSettings(tmp_path / "ui.json"))
    for name in ("Keys", "Pads", "Old"):
        midi._infos[name] = MidiDeviceInfo(
            device_id=name, name=name, input_name=None, output_name=None,
            input_port=None, output_port=None)
    yield made
    dispose_window(made, midi)


class Prompt:
    def __init__(self, monkeypatch, answer):
        self.texts = []
        self.answer = answer
        monkeypatch.setattr(keyboards_panel, "confirm", self)

    def __call__(self, parent, title, text, **kwargs):
        self.texts.append(text)
        assert kwargs["confirm_text"] == "Force"
        return self.answer


def reserve(window, device_id, channel):
    """A channel the driver remembers for a device (saved configuration)."""
    window.midi_service.driver._preferences.setdefault(device_id, {})["channel"] = channel


def settle(window):
    window.midi_service._pool.waitForDone(5000)


def assigned(window, name, device_id, kind="Manual"):
    keyboard = window.organ_service.add_keyboard(name, kind, device_id)
    if device_id:
        reserve(window, device_id, keyboard.channel)
    return keyboard


def test_changing_to_a_free_device_does_not_trip_over_the_old_one(window, monkeypatch):
    prompt = Prompt(monkeypatch, False)
    great = assigned(window, "Great", "Keys")
    errors = []
    monkeypatch.setattr(window, "_show_error", errors.append)
    window._change_keyboard_device(great, "Pads")
    settle(window)
    assert errors == [] and prompt.texts == []
    assert (great.device_id, great.channel) == ("Pads", 1)
    assert window.midi_service.driver.reserved_channels.get("Keys") != 1


def test_busy_channel_names_the_holder_and_cancel_changes_nothing(window, monkeypatch):
    prompt = Prompt(monkeypatch, False)
    great = assigned(window, "Great", "Keys")
    swell = assigned(window, "Swell", UNASSIGNED_DEVICE)
    reserve(window, "Pads", 1)
    window._change_keyboard_device(swell, "Pads")
    settle(window)
    assert len(prompt.texts) == 1
    assert "Logical channel 1" in prompt.texts[0]
    assert "Keys" in prompt.texts[0] and "Great" in prompt.texts[0]
    assert (great.device_id, great.channel) == ("Keys", 1)
    assert swell.device_id == UNASSIGNED_DEVICE


def test_force_takes_the_channel_and_clears_the_holder(window, monkeypatch):
    Prompt(monkeypatch, True)
    great = assigned(window, "Great", "Keys")
    swell = assigned(window, "Swell", UNASSIGNED_DEVICE)
    reserve(window, "Pads", 1)
    window._change_keyboard_device(swell, "Pads")
    settle(window)
    assert (swell.device_id, swell.channel) == ("Pads", 1)
    assert great.device_id == UNASSIGNED_DEVICE and great.channel != 1
    assert window.midi_service.driver.reserved_channels.get("Keys") != 1


def test_force_releases_a_reservation_of_a_device_without_a_keyboard(window, monkeypatch):
    prompt = Prompt(monkeypatch, True)
    great = assigned(window, "Great", "Keys")
    reserve(window, "Old", great.channel)
    window._change_keyboard_device(great, "Pads")
    settle(window)
    assert "Old" in prompt.texts[0]
    assert (great.device_id, great.channel) == ("Pads", 1)
    assert "Old" not in window.midi_service.driver.reserved_channels


def test_adding_a_keyboard_on_a_busy_channel_offers_force(window, monkeypatch):
    prompt = Prompt(monkeypatch, True)
    great = assigned(window, "Great", "Keys")
    reserve(window, "Pads", 1)

    class Add:
        keyboard_name, keyboard_type, device_id = "Swell", "Manual", "Pads"

        def __init__(self, *args):
            pass

        def exec(self):
            return QDialog.DialogCode.Accepted

    monkeypatch.setattr(keyboards_panel, "AddKeyboardDialog", Add)
    window._add_keyboard()
    settle(window)
    assert len(prompt.texts) == 1
    swell = window.organ_service.state.keyboards[-1]
    assert (swell.name, swell.device_id, swell.channel) == ("Swell", "Pads", 1)
    assert great.device_id == UNASSIGNED_DEVICE


def test_leaving_a_shared_device_takes_a_free_channel(window, monkeypatch):
    prompt = Prompt(monkeypatch, False)
    great = assigned(window, "Great", "Keys")
    choir = window.organ_service.add_keyboard("Choir", "Manual", "Keys")
    window._change_keyboard_device(great, "Pads")
    settle(window)
    assert prompt.texts == []
    assert great.device_id == "Pads" and great.channel != choir.channel
    assert choir.device_id == "Keys" and choir.channel == 1
