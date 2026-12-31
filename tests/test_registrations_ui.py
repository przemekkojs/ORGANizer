"""The 0..5 and X buttons on the Console and the ticks on Registers."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import QCheckBox, QPushButton  # noqa: E402

from organizer.models import midi_control_id  # noqa: E402
from tests.test_console_tab import close, make_window  # noqa: E402
from tests.test_divisionals import populate  # noqa: E402


@pytest.fixture
def env(tmp_path):
    window, organ, midi = make_window(tmp_path, populate)
    # No host to mirror a change here: apply it to the model at once.
    organ._request_change = lambda *args: False
    yield window, organ
    close(window, midi)


def _tab(window, title):
    tabs = window.tab_widget
    for index in range(tabs.count()):
        if tabs.tabText(index) == title:
            tabs.setCurrentIndex(index)
            return
    raise AssertionError(title)


def test_ticks_on_registers_and_buttons_on_the_console(env):
    window, organ = env
    great = organ.state.keyboards[0]
    voice = great.voice_ids[0]
    _tab(window, "Registers")
    box = window.findChild(QCheckBox, f"voice-registration-{great.object_id}-{voice}-3")
    assert not box.isChecked()
    box.setChecked(True)
    assert great.registrations == {3: [voice]}

    _tab(window, "Console")

    def button(index):
        return window._console_scroll.findChild(
            QPushButton, f"console-registration-{great.object_id}-{index}")

    assert [button(i).text() for i in range(7)] == ["0", "1", "2", "3", "4", "5", "X"]
    assert [button(i).property("registration") for i in (0, 1, 6)] == [
        "accent", "number", "accent"]
    button(3).click()
    assert great.registration == 3 and button(3).isChecked()
    assert organ.state.voices[voice].is_enabled

    control = midi_control_id("registration", great.object_id, 0)
    window._assignment_message_received("great", [0x90, 1, 127], True, [control])
    assert great.registration is None and not button(3).isChecked()


def test_x_clears_the_ticked_boxes_on_registers(env):
    window, organ = env
    great = organ.state.keyboards[0]
    voice = great.voice_ids[0]
    organ.set_voice_enabled(voice, True)
    window._render_all()
    _tab(window, "Registers")
    window._press_registration(great.object_id, 6)
    assert not window._voice_toggles[voice][0].isChecked()
