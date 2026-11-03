"""Offscreen smoke test: build MainWindow over populated services and render."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QCheckBox  # noqa: E402

from organizer.services.midi_service import MidiService  # noqa: E402
from organizer.services.organ_service import OrganService  # noqa: E402
from organizer.ui.main_window import MainWindow  # noqa: E402
from tests.fakes import FakeRtMidi  # noqa: E402


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_main_window_renders_populated_state(tmp_path):
    app = _app()
    organ = OrganService(tmp_path / "organizer.json")
    midi = MidiService(organ, rtmidi_module=FakeRtMidi(["Device", "ORGANizer-Input", "ORGANizer-Output"]))
    window = None
    try:
        organ.create_empty_profile("Smoke")
        great = organ.add_keyboard("Great", "Manual", "great")
        swell = organ.add_keyboard("Swell", "Manual", "swell")
        voices = [
            organ.add_voice(great.object_id, "Principal 8"),
            organ.add_voice(great.object_id, "Octave 4"),
            organ.add_voice(swell.object_id, "Gedackt 8"),
        ]
        organ.add_controller("Swell", "Swell Pedal", "great", 11)
        organ.add_controller("Crescendo", "Crescendo", "great", 12)
        organ.add_controller("Combinations", "Combinations", "combo", 13)
        organ.add_general_swell("General Swell", "great", 14)
        organ.create_general("Tutti")
        organ.create_combination_config("Set A")
        organ.create_crescendo_config("Cresc A")
        organ.add_crescendo_stage()

        window = MainWindow(organ, midi)
        window._render_all()
        app.processEvents()

        assert window.tab_widget.count() == 8
        for voice in voices:
            assert voice.voice_id in window._voice_toggles
        assert window.voices_body.count() == 2
        assert window.keyboard_body.count() >= 2
        assert window.findChildren(QCheckBox)
        # Second render must be idempotent.
        window._render_all()
        app.processEvents()
        assert window.tab_widget.count() == 8
    finally:
        if window is not None:
            window._message_timer.stop()
            window.close()
        midi.shutdown()


def test_main_window_poll_does_not_sync_outputs(tmp_path):
    _app()
    organ = OrganService(tmp_path / "organizer.json")
    midi = MidiService(organ, rtmidi_module=FakeRtMidi(["Device", "ORGANizer-Input", "ORGANizer-Output"]))
    calls = []
    midi.sync_control_outputs = lambda *args, **kwargs: calls.append(args)
    window = None
    try:
        window = MainWindow(organ, midi)
        window._message_timer.stop()
        window._poll_midi()
        window._poll_midi()
        assert calls == []
        assert not hasattr(MainWindow, "_sync_control_outputs")
    finally:
        if window is not None:
            window.close()
        midi.shutdown()


def test_device_dialog_toggles_echoes_flag(tmp_path):
    from midi.device import MidiDeviceInfo
    from organizer.ui.dialogs.midi_devices_dialog import MidiDevicesDialog

    _app()
    organ = OrganService(tmp_path / "organizer.json")
    organ.set_device_infos(
        [MidiDeviceInfo("panel", "Panel", "Panel", "Panel", 0, 0)]
    )
    midi = MidiService(organ, rtmidi_module=FakeRtMidi(["Panel"]))
    try:
        dialog = MidiDevicesDialog(midi)
        checkbox = dialog._echo_toggles["panel"]
        assert not checkbox.isChecked()
        checkbox.click()
        assert organ.device_echoes("panel") is True
        checkbox.click()
        assert organ.device_echoes("panel") is False
        dialog.close()
    finally:
        midi.shutdown()
