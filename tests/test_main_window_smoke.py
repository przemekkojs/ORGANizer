"""Offscreen smoke test: build MainWindow over populated services and render."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import shiboken6  # noqa: E402
from PySide6.QtCore import QThreadPool  # noqa: E402
from PySide6.QtWidgets import QApplication, QCheckBox  # noqa: E402

from organizer.services.midi_service import MidiService  # noqa: E402
from organizer.services.organ_service import OrganService  # noqa: E402
from organizer.ui.main_window import MainWindow  # noqa: E402
from tests.fakes import FakeRtMidi  # noqa: E402
from tests.qt_support import dispose_window  # noqa: E402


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

        assert window.tab_widget.count() == 11  # incl. Engine and About
        for voice in voices:
            assert voice.voice_id in window._voice_toggles
        # General canceler row + 2 keyboards + Floating Division
        assert window.voices_body.count() == 4
        assert window.keyboard_body.count() >= 2
        assert window.findChildren(QCheckBox)
        # Second render must be idempotent.
        window._render_all()
        app.processEvents()
        assert window.tab_widget.count() == 11  # incl. Engine and About
    finally:
        dispose_window(window, midi)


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
        dispose_window(window, midi)


def _engine_threads(midi):
    driver = midi.driver
    threads = (driver._input_thread, driver._output_thread, driver._timer_thread)
    return [thread for thread in threads if thread is not None and thread.is_alive()]


def test_closed_window_does_not_start_engine_later(tmp_path):
    """MidiService.start is queued with QTimer.singleShot(0) at construction;
    a window closed before the event loop runs must not start the engine
    afterwards (leaked engine threads slowed and crashed the GUI tests)."""
    app = _app()
    organ = OrganService(tmp_path / "organizer.json")
    midi = MidiService(
        organ,
        rtmidi_module=FakeRtMidi(["Device", "ORGANizer-Input", "ORGANizer-Output"]),
    )
    organ.create_empty_profile("Closed")
    window = MainWindow(organ, midi)
    dispose_window(window, midi)
    assert not shiboken6.isValid(window)  # really deleted, not leaked

    app.processEvents()
    QThreadPool.globalInstance().waitForDone(2000)
    app.processEvents()

    assert not midi.driver.running
    assert _engine_threads(midi) == []


def test_importing_the_window_module_keeps_numpy_out():
    import subprocess
    import sys
    from pathlib import Path

    code = ("import organizer.ui.main_window, sys; "
            "print('numpy' in sys.modules)")
    run = subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[1],
                         capture_output=True, text=True, timeout=120,
                         env={**__import__('os').environ, "QT_QPA_PLATFORM": "offscreen"})
    assert run.stdout.strip() == "False", run.stdout + run.stderr


def test_tab_order(tmp_path):
    from tests.test_console_tab import close, make_window

    window, _organ, midi = make_window(tmp_path)
    try:
        tabs = [window.tab_widget.tabText(i) for i in range(window.tab_widget.count())]
        assert tabs == [
            "Instrument", "Keyboards", "Registers", "Swells", "Crescendo",
            "Generals", "Combinations", "Engine", "Harmonizer", "Console", "About",
        ]
    finally:
        close(window, midi)
