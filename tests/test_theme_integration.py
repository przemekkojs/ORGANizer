"""Theme + application integration: startup, runtime switching, painters, state."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication, QCheckBox  # noqa: E402

from organizer.services.midi_service import MidiService  # noqa: E402
from organizer.services.organ_service import OrganService  # noqa: E402
from organizer.ui.main_window import MainWindow  # noqa: E402
from organizer.ui.theming.bootstrap import install_theme, switch_theme  # noqa: E402
from organizer.ui.theming.manager import ThemeManager, current_theme_manager  # noqa: E402
from organizer.ui.theming.settings import UiSettings  # noqa: E402
from organizer.ui.widgets.console_toggle import ConsoleToggle, IndicatorRow  # noqa: E402
from tests.fakes import FakeRtMidi  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _reset_stylesheet(app):
    yield
    app.setStyleSheet("")


# ---- startup --------------------------------------------------------------

def test_install_theme_defaults_to_graphite(app, tmp_path):
    manager = install_theme(app, UiSettings(tmp_path / "ui.json"))
    assert manager.theme_name == "graphite"
    assert app.styleSheet() == manager.stylesheet() != ""
    assert current_theme_manager() is manager


def test_install_theme_uses_saved_theme(app, tmp_path):
    settings = UiSettings(tmp_path / "ui.json")
    settings.save_theme("midnight")
    manager = install_theme(app, UiSettings(tmp_path / "ui.json"))
    assert manager.theme_name == "midnight"


def test_install_theme_with_unknown_saved_theme_falls_back(app, tmp_path):
    settings = UiSettings(tmp_path / "ui.json")
    settings.save_theme("nonexistent")
    manager = install_theme(app, UiSettings(tmp_path / "ui.json"))
    assert manager.theme_name == "graphite"


def test_switch_theme_persists_only_on_success(app, tmp_path):
    settings = UiSettings(tmp_path / "ui.json")
    manager = install_theme(app, settings)
    assert switch_theme(manager, settings, "light") is True
    assert UiSettings(tmp_path / "ui.json").theme == "light"
    assert switch_theme(manager, settings, "nonexistent") is False
    assert UiSettings(tmp_path / "ui.json").theme == "light"
    assert manager.theme_name == "graphite"


# ---- painters -------------------------------------------------------------

def _pixel(widget, x, y):
    widget.resize(widget.size())
    return widget.grab().toImage().pixelColor(x, y)


def test_console_toggle_paints_with_theme_colors_and_repaints(app, tmp_path):
    manager = install_theme(app, UiSettings(tmp_path / "ui.json"))
    toggle = ConsoleToggle("Principal", "hand", 1)
    toggle.set_scale(80, 80)
    toggle.set_checked(True)
    toggle.show()
    x, y = toggle.width() - 6, toggle.height() // 2
    assert _pixel(toggle, x, y).name() == manager.color("toggle_on").name()
    manager.set_theme("light")
    assert _pixel(toggle, x, y).name() == manager.color("toggle_on").name()
    assert manager.color("toggle_on").name() != ThemeManager().color("toggle_on").name()
    toggle.close()


def test_unchecked_toggle_uses_surface_elevated(app, tmp_path):
    manager = install_theme(app, UiSettings(tmp_path / "ui.json"))
    toggle = ConsoleToggle("Principal", "hand", 0)
    toggle.set_scale(80, 80)
    toggle.show()
    x, y = toggle.width() - 6, toggle.height() // 2
    assert _pixel(toggle, x, y).name() == manager.color("surface_elevated").name()
    toggle.close()


def test_indicators_are_background_when_off_and_inverted_when_lit(app, tmp_path):
    manager = install_theme(app, UiSettings(tmp_path / "ui.json"))
    row = IndicatorRow(1)
    row.set_indicator_size(14)
    row.show()
    row.resize(row.sizeHint())
    background = manager.color("background")
    inverse = (255 - background.red(), 255 - background.green(), 255 - background.blue())
    row.set_states(False, False, False, [False])
    for indicator in row.indicators:
        c = indicator.grab().toImage().pixelColor(7, 7)
        assert c.name() == background.name()
    row.set_states(True, True, True, [True])
    for indicator in row.indicators:
        c = indicator.grab().toImage().pixelColor(7, 7)
        assert (c.red(), c.green(), c.blue()) == inverse
    row.close()


# ---- runtime switching keeps application state ----------------------------

def test_theme_switch_keeps_window_and_state(app, tmp_path):
    organ = OrganService(tmp_path / "organizer.json")
    midi = MidiService(
        organ, rtmidi_module=FakeRtMidi(["Device", "ORGANizer-Input", "ORGANizer-Output"])
    )
    window = None
    try:
        organ.create_empty_profile("Theme")
        great = organ.add_keyboard("Great", "Manual", "great")
        voice = organ.add_voice(great.object_id, "Principal 8")
        organ.create_general("Tutti")
        manager = install_theme(app, UiSettings(tmp_path / "ui.json"))
        window = MainWindow(organ, midi)
        window.show()
        window._render_all()
        app.processEvents()

        state_before = organ.state
        voices_before = dict(organ.state.voices)
        enabled_before = {k: v.is_enabled for k, v in organ.state.voices.items()}
        driver_before = midi.driver
        toggle = window._voice_toggles[voice.voice_id][0]
        widgets_before = window.findChildren(QCheckBox)

        renders = []
        original_render = window._render_all
        window._render_all = lambda *a, **k: (renders.append(1), original_render(*a, **k))[1]
        for name in ("light", "midnight", "graphite"):
            assert manager.set_theme(name)  # synchronous: no event loop needed
        assert renders == []  # switching never rebuilds the UI

        assert organ.state is state_before
        assert dict(organ.state.voices) == voices_before
        assert {k: v.is_enabled for k, v in organ.state.voices.items()} == enabled_before
        assert midi.driver is driver_before
        assert window._voice_toggles[voice.voice_id][0] is toggle
        assert window.findChildren(QCheckBox) == widgets_before
    finally:
        if window is not None:
            window._message_timer.stop()
            window.close()
        midi.shutdown()


def test_full_window_builds_with_stylesheet_applied(app, tmp_path):
    organ = OrganService(tmp_path / "organizer.json")
    midi = MidiService(
        organ, rtmidi_module=FakeRtMidi(["Device", "ORGANizer-Input", "ORGANizer-Output"])
    )
    window = None
    try:
        install_theme(app, UiSettings(tmp_path / "ui.json"))
        organ.create_empty_profile("Styled")
        window = MainWindow(organ, midi)
        window.show()
        window._render_all()
        app.processEvents()
        assert window.tab_widget.count() == 8
        for index in range(window.tab_widget.count()):
            window.tab_widget.setCurrentIndex(index)
            app.processEvents()
    finally:
        if window is not None:
            window.close()


def _wcag(a, b):
    def lum(c):
        def ch(v):
            v = v / 255
            return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
        return 0.2126 * ch(c.red()) + 0.7152 * ch(c.green()) + 0.0722 * ch(c.blue())
    high, low = sorted((lum(a), lum(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def test_coupler_labels_reach_wcag_aa_in_every_theme(app, tmp_path):
    import re
    from PySide6.QtGui import QColor
    manager = install_theme(app, UiSettings(tmp_path / "ui.json"))
    try:
        for theme in ("graphite", "midnight", "light"):
            manager.set_theme(theme)
            for variant in ("coupler-super", "coupler", "coupler-sub"):
                toggle = ConsoleToggle("8' Super", "coupler", 0, variant=variant)
                for lit in (False, True):
                    toggle.set_checked(lit)
                    label = QColor(re.search(
                        r"color:\s*(#[0-9a-fA-F]{6})", toggle.name_label.styleSheet()
                    ).group(1))
                    ratio = _wcag(label, toggle.fill_color())
                    assert ratio >= 4.5, (theme, variant, lit, round(ratio, 2))
    finally:
        manager.set_theme("graphite")
