"""Render counters on MainWindow used by the benchmark harness."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from organizer.services.midi_service import MidiService  # noqa: E402
from organizer.services.organ_service import OrganService  # noqa: E402
from organizer.ui.main_window import MainWindow  # noqa: E402
from organizer.ui.render_scope import PANEL_TAB_KEYS, Panel  # noqa: E402
from tests.fakes import FakeRtMidi  # noqa: E402
from tests.qt_support import dispose_window  # noqa: E402


def _make(tmp_path, populate=None):
    QApplication.instance() or QApplication([])
    organ = OrganService(tmp_path / "organizer.json")
    midi = MidiService(
        organ,
        rtmidi_module=FakeRtMidi(["Device", "ORGANizer-Input", "ORGANizer-Output"]),
    )
    organ.create_empty_profile("Counters")
    if populate is not None:
        populate(organ)
    window = MainWindow(organ, midi)
    window._message_timer.stop()
    return window, organ, midi


def _close(window, midi):
    dispose_window(window, midi)


def _populate(organ):
    great = organ.add_keyboard("Great", "Manual", "great")
    organ.add_voice(great.object_id, "Principal 8")
    organ.add_controller("Swell", "Swell Pedal", "great", 11)
    organ.add_controller("Crescendo", "Crescendo", "great", 12)
    organ.create_general("Tutti")


def _tab_index(window, title):
    for index in range(window.tab_widget.count()):
        if window.tab_widget.tabText(index) == title:
            return index
    raise AssertionError(f"no tab {title!r}")


def _show_panel_tab(window, panel):
    window.tab_widget.setCurrentIndex(_tab_index(window, PANEL_TAB_KEYS[panel]))


@pytest.fixture
def env(tmp_path):
    window, organ, midi = _make(tmp_path, _populate)
    yield window, organ, midi
    _close(window, midi)


def test_render_all_counts_every_panel_once(tmp_path):
    window, _, midi = _make(
        tmp_path, lambda organ: organ.add_keyboard("Great", "Manual", "great")
    )
    try:
        window.reset_render_stats()
        window._render_all()
        assert window.render_stats["all"] == 1
        for panel in Panel:
            assert window.render_stats[panel.name] == 1
    finally:
        _close(window, midi)


def test_panel_tab_keys_match_window_tab_titles(env):
    window, _, _ = env
    titles = {
        window.tab_widget.tabText(index)
        for index in range(window.tab_widget.count())
    }
    for panel in Panel:
        assert PANEL_TAB_KEYS[panel] in titles, panel
    # Every tab except Console is owned by a panel (Crescendo has its own tab).
    assert set(PANEL_TAB_KEYS.values()) == titles - {"Console", "About"}


def test_refresh_voices_does_not_rebuild_keyboards(env):
    window, _, _ = env
    _show_panel_tab(window, Panel.VOICES)
    keyboard_card = window.keyboard_body.itemAt(0).widget()
    voices_before = window.voices_body.itemAt(0).widget()
    window.reset_render_stats()
    window._refresh(Panel.VOICES)
    assert window.keyboard_body.itemAt(0).widget() is keyboard_card
    assert window.voices_body.itemAt(0).widget() is not voices_before
    assert window.render_stats == {"VOICES": 1}


def test_refresh_keeps_other_panels_controller_views(env):
    window, organ, _ = env
    _show_panel_tab(window, Panel.CONTROLLERS)
    crescendo_id = organ.state.crescendo.object_id
    crescendo_view = window._controller_views[crescendo_id]
    window._refresh(Panel.CONTROLLERS)
    assert window._controller_views[crescendo_id] is crescendo_view
    swell_id = organ.state.swells[0].object_id
    assert swell_id in window._controller_views


def test_hidden_panel_renders_once_when_tab_shown(env):
    window, _, _ = env
    window.tab_widget.setCurrentWidget(window.console_page)
    window.reset_render_stats()
    window._refresh(Panel.VOICES)
    assert "VOICES" not in window.render_stats
    _show_panel_tab(window, Panel.VOICES)
    assert window.render_stats["VOICES"] == 1
    _show_panel_tab(window, Panel.KEYBOARDS)
    _show_panel_tab(window, Panel.VOICES)
    assert window.render_stats["VOICES"] == 1
    assert "KEYBOARDS" not in window.render_stats


def test_refresh_on_hidden_tab_defers_until_shown(env):
    window, _, _ = env
    _show_panel_tab(window, Panel.KEYBOARDS)
    window.reset_render_stats()
    window._refresh(Panel.GENERALS)
    assert "GENERALS" not in window.render_stats
    _show_panel_tab(window, Panel.GENERALS)
    assert window.render_stats["GENERALS"] == 1


def test_refresh_on_console_refreshes_console_only(env):
    window, _, _ = env
    window.tab_widget.setCurrentWidget(window.console_page)
    calls = []
    window._console_refresh = lambda *args: calls.append(args)
    window.reset_render_stats()
    window._refresh(Panel.VOICES, Panel.KEYBOARDS)
    assert calls
    assert window.render_stats == {}


def test_refresh_runs_engine_routes_even_when_hidden(env):
    window, _, midi = env
    calls = []
    midi.refresh_engine_routes = lambda: calls.append(1)
    window.tab_widget.setCurrentWidget(window.console_page)
    window._refresh(Panel.VOICES)
    assert calls == [1]
    _show_panel_tab(window, Panel.KEYBOARDS)
    window._refresh(Panel.GENERALS)
    assert calls == [1, 1]


def test_zero_keyboards_refresh_of_every_panel_does_not_raise(tmp_path):
    window, _, midi = _make(tmp_path)
    try:
        for panel in Panel:
            _show_panel_tab(window, panel)
            window._refresh(panel)
            window._render_panel(panel)
        window._refresh(*Panel)
    finally:
        _close(window, midi)
