"""Console tab tests (offscreen Qt)."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from organizer.services.midi_service import MidiService  # noqa: E402
from organizer.services.organ_service import OrganService  # noqa: E402
from organizer.ui.main_window import MainWindow  # noqa: E402
from tests.fakes import FakeRtMidi  # noqa: E402


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def make_window(tmp_path, populate=None):
    _app()
    organ = OrganService(tmp_path / "organizer.json")
    midi = MidiService(
        organ,
        rtmidi_module=FakeRtMidi(["Device", "ORGANizer-Input", "ORGANizer-Output"]),
    )
    organ.create_empty_profile("Smoke")
    if populate:
        populate(organ)
    window = MainWindow(organ, midi)
    return window, organ, midi


def close(window, midi):
    window._message_timer.stop()
    window.close()
    midi.shutdown()


@pytest.fixture
def env(tmp_path):
    def populate(organ):
        great = organ.add_keyboard("Great", "Manual", "great")
        swell = organ.add_keyboard("Swell", "Manual", "swell")
        organ.add_voice(great.object_id, "Principal 8")
        organ.add_voice(swell.object_id, "Gedackt 8")
        organ.create_general("Tutti")

    window, organ, midi = make_window(tmp_path, populate)
    yield window, organ, midi
    close(window, midi)


def test_tab_count_still_8(env):
    window, _, _ = env
    assert window.tab_widget.count() == 8


def test_render_all_skips_widgets_while_console_active(env):
    window, _, midi = env
    calls = {"voices": 0, "routes": 0}
    window._render_voices = lambda: calls.__setitem__("voices", calls["voices"] + 1)
    original = midi.refresh_engine_routes
    midi.refresh_engine_routes = lambda: (
        calls.__setitem__("routes", calls["routes"] + 1), original()
    )[1]
    window.tab_widget.setCurrentWidget(window.console_page)
    assert window._console_active()
    window._render_all()
    assert calls["voices"] == 0
    assert calls["routes"] >= 1
    assert window._widgets_stale is True


def test_leaving_console_renders_stale_widgets(env):
    window, _, _ = env
    count = {"n": 0}
    window._render_voices = lambda: count.__setitem__("n", count["n"] + 1)
    window.tab_widget.setCurrentWidget(window.console_page)
    window._render_all()
    assert count["n"] == 0
    window.tab_widget.setCurrentIndex(0)
    assert count["n"] == 1
    assert window._widgets_stale is False
