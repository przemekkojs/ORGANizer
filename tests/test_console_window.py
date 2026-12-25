"""The second Console window: the other half of the console (offscreen Qt)."""
import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QCoreApplication, QObject, QRect  # noqa: E402
from PySide6.QtGui import QShortcut  # noqa: E402
from PySide6.QtWidgets import QApplication, QPushButton, QSlider, QWidget  # noqa: E402

from organizer.services.midi_service import MidiService  # noqa: E402
from organizer.services.organ_service import OrganService  # noqa: E402
from organizer.ui.console_window import visible_geometry  # noqa: E402
from organizer.ui.main_window import MainWindow  # noqa: E402
from organizer.ui.theming.settings import UiSettings  # noqa: E402
from tests.fakes import FakeRtMidi  # noqa: E402
from tests.qt_support import dispose_window  # noqa: E402


def make_window(tmp_path, keyboards=("Great", "Swell"), settings=None):
    QApplication.instance() or QApplication([])
    organ = OrganService(tmp_path / "organizer.json")
    midi = MidiService(organ, rtmidi_module=FakeRtMidi(
        ["Device", "ORGANizer-Input", "ORGANizer-Output"]))
    organ.create_empty_profile("Smoke")
    for name in keyboards:
        keyboard = organ.add_keyboard(name, "Manual", name.lower())
        organ.add_voice(keyboard.object_id, f"{name} 8")
    organ.create_general("Tutti")
    window = MainWindow(organ, midi, ui_settings=settings
                        or UiSettings(tmp_path / "ui.json"))
    window.tab_widget.setCurrentWidget(window.console_page)
    return window, organ, midi


@pytest.fixture
def env(tmp_path):
    window, organ, midi = make_window(tmp_path)
    window.second_console_action.setChecked(True)
    yield window, organ, midi
    dispose_window(window, midi)


def process(until=lambda: True):
    """Run queued events (register changes are applied through them)."""
    deadline = time.monotonic() + 2.0
    while True:
        for _ in range(3):
            QCoreApplication.processEvents()
        if until() or time.monotonic() > deadline:
            return
        time.sleep(0.01)


def second(window) -> QWidget:
    return window.second_console


def has(root, name) -> bool:
    return root.findChild(QObject, name) is not None


def ids(organ):
    return [k.object_id for k in organ.state.keyboards]


def voice_of(organ, keyboard_index):
    keyboard = organ.state.keyboards[keyboard_index]
    return organ.state.voices[keyboard.voice_ids[0]]


def test_the_menu_opens_and_closes_the_window(env):
    window, organ, _ = env
    assert second(window) is not None and second(window).isVisible()
    assert second(window).parent() is None
    window.second_console_action.setChecked(False)
    assert second(window) is None
    for keyboard_id in ids(organ):
        assert has(window.console_page, f"console-group-{keyboard_id}")


def test_keyboards_are_split(env):
    window, organ, _ = env
    great, swell = ids(organ)
    assert has(window.console_page, f"console-group-{great}")
    assert not has(window.console_page, f"console-group-{swell}")
    assert has(second(window), f"console-group-{swell}")
    assert not has(second(window), f"console-group-{great}")
    assert has(window.console_page, f"console-coupler-block-{great}")
    assert has(second(window), f"console-coupler-block-{swell}")
    assert not has(second(window), f"console-coupler-block-{great}")


def test_shared_panels_in_both_and_aids_only_in_the_main_one(env):
    window, organ, _ = env
    for root in (window.console_page, second(window)):
        for name in ("console-profile-name", "console-combinations",
                     "console-generals", "console-crescendo",
                     "console-cancelers-general-row"):
            assert has(root, name), name
    for name in ("concert-mode", "console-aids", "console-transpose"):
        assert has(window.console_page, name), name
        assert not has(second(window), name), name


def test_one_keyboard_has_couplers_here_and_voices_there(tmp_path):
    window, organ, midi = make_window(tmp_path, keyboards=("Great",))
    window.second_console_action.setChecked(True)
    great = ids(organ)[0]
    assert has(window.console_page, "console-couplers")
    assert not has(window.console_page, f"console-group-{great}")
    assert has(second(window), f"console-group-{great}")
    assert not has(second(window), "console-couplers")
    dispose_window(window, midi)


def test_a_press_in_the_second_window_updates_the_main_one(env):
    window, organ, _ = env
    voice = voice_of(organ, 1)
    button = second(window).view._console_voice_toggles[voice.voice_id][0]
    button.clicked_toggle.emit()
    process(lambda: voice.enabled and button.isChecked())
    assert voice.enabled
    assert button.isChecked()
    set_button = second(window).findChild(QPushButton, "console-comb-set")
    set_button.setChecked(True)
    assert window.console_comb_set.isChecked()


def test_a_press_in_the_main_window_updates_the_second(env):
    window, organ, _ = env
    window.console_page.findChild(QPushButton, "console-general-0").click()
    assert second(window).findChild(QPushButton, "console-general-0").isChecked()
    window._select_combination_digit(3)
    process()
    number = second(window).view.console_comb_number.text()
    assert number == window.console_comb_number.text()


def test_a_press_on_the_registers_tab_updates_the_second(env):
    window, organ, _ = env
    window.tab_widget.setCurrentIndex(0)
    voice = voice_of(organ, 1)
    window._update_voice(voice, enabled=True)
    window._tremolo_toggled(ids(organ)[1], True)
    process()
    view = second(window).view
    assert view._console_voice_toggles[voice.voice_id][0].isChecked()
    assert view._console_tremolo_toggles[ids(organ)[1]][0].isChecked()


def test_a_renamed_and_a_new_keyboard_rebuild_both(env):
    window, organ, _ = env
    window.tab_widget.setCurrentIndex(0)
    organ.add_keyboard("Positive", "Manual", "positive")
    window._refresh(*window._register_panels())
    process()
    great, swell, positive = ids(organ)
    assert has(second(window), f"console-group-{swell}")
    assert has(second(window), f"console-group-{positive}")


def test_loading_a_profile_rebuilds_the_second(env):
    window, organ, _ = env
    before = second(window).view._console_voice_toggles
    organ.create_empty_profile("Other")
    window._render_all()
    assert second(window).view._console_voice_toggles is not before


def test_a_crescendo_move_shows_in_both(env):
    window, organ, _ = env
    organ.add_crescendo_stage()
    organ.add_crescendo_stage()
    window._render_all()
    organ.update_controller(
        "Crescendo", organ.state.crescendo.object_id, active=True)
    window._console_refresh()
    slider = second(window).findChild(QWidget, "console-crescendo").findChild(QSlider)
    slider.setValue(1)
    process()
    main = window.console_page.findChild(QWidget, "console-crescendo").findChild(QSlider)
    assert main.value() == 1


def test_closing_the_window_restores_the_console_and_is_remembered(env):
    window, organ, _ = env
    second(window).close()
    assert second(window) is None
    assert not window.second_console_action.isChecked()
    assert window._ui_settings.second_console["open"] is False
    assert has(window.console_page, f"console-group-{ids(organ)[1]}")


def test_closing_the_main_window_keeps_it_open_for_next_time(tmp_path):
    path = tmp_path / "ui.json"
    window, organ, midi = make_window(tmp_path, settings=UiSettings(path))
    window.second_console_action.setChecked(True)
    other = second(window)
    other.setGeometry(40, 50, 900, 700)
    window.close()
    assert not other.isVisible()
    saved = UiSettings(path).second_console
    assert saved["open"] is True
    assert saved["geometry"][2:] == [900, 700]
    dispose_window(window, midi)

    again, _, midi = make_window(tmp_path / "again", settings=UiSettings(path))
    assert again.second_console is None
    again.restore_second_console()
    assert again.second_console.width() == 900
    dispose_window(again, midi)


def test_f11_and_escape(env):
    window, _, _ = env
    other = second(window)
    other.toggle_fullscreen()
    assert other.isFullScreen()
    other.leave_fullscreen()
    assert not other.isFullScreen()
    keys = {s.key().toString() for s in other.findChildren(
        QShortcut)}
    assert keys == {"F11", "Esc"}


def test_geometry_on_no_monitor_moves_to_the_primary_one():
    screens = [QRect(0, 0, 1920, 1080), QRect(1920, 0, 1280, 1024)]
    assert visible_geometry([2000, 10, 800, 600], screens) == QRect(2000, 10, 800, 600)
    moved = visible_geometry([5000, 10, 800, 600], screens)
    assert screens[0].contains(moved) and moved.size().width() == 800
    too_big = visible_geometry([-9000, 0, 4000, 3000], screens)
    assert too_big == screens[0]
