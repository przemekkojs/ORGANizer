"""Render counters on MainWindow used by the benchmark harness."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from organizer.services.midi_service import MidiService  # noqa: E402
from organizer.services.organ_service import OrganService  # noqa: E402
from organizer.ui.main_window import MainWindow  # noqa: E402
from tests.fakes import FakeRtMidi  # noqa: E402


def test_render_all_counts_every_panel_once(tmp_path):
    QApplication.instance() or QApplication([])
    organ = OrganService(tmp_path / "organizer.json")
    midi = MidiService(organ, rtmidi_module=FakeRtMidi(["Device", "ORGANizer-Input", "ORGANizer-Output"]))
    window = None
    try:
        organ.create_empty_profile("Counters")
        organ.add_keyboard("Great", "Manual", "great")
        window = MainWindow(organ, midi)
        window.reset_render_stats()
        window._render_all()
        assert window.render_stats["all"] == 1
    finally:
        if window is not None:
            window.close()
        midi.shutdown()
