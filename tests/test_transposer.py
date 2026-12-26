"""Transposer: -11..+11 semitones on every keyboard, never saved."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

from midi import MidiDevice  # noqa: E402
from midi.communication_driver import MidiCommunicationDriver  # noqa: E402
from tests.fakes import FakeRtMidi  # noqa: E402


@pytest.fixture
def rig(tmp_path):
    rtmidi = FakeRtMidi(["keys"], ["keys"])
    driver = MidiCommunicationDriver(None, rtmidi_module=rtmidi)
    driver.register_device(MidiDevice("keys", "keys", rtmidi_module=rtmidi), channel=1)
    driver.set_keyboard_couplers([(1, 1, 0)])
    events = []
    driver.add_virtual_note_listener(lambda c, n, on: events.append((n, on)))
    return driver, events


def play(driver, note, on=True):
    driver.process_device_message("keys", [0x90 if on else 0x80, note, 100 if on else 0])


def test_shifts_output(rig):
    driver, events = rig
    driver.set_transpose(2)
    play(driver, 60)
    play(driver, 60, on=False)
    assert events == [(62, True), (62, False)]


def test_held_notes_move_and_none_stick(rig):
    driver, events = rig
    play(driver, 60)
    driver.set_transpose(-3)
    assert events[1:] == [(60, False), (57, True)]
    play(driver, 60, on=False)
    assert events[-1] == (57, False)


def test_out_of_range_is_dropped(rig):
    driver, events = rig
    driver.set_transpose(11)
    play(driver, 120)
    play(driver, 120, on=False)
    assert events == []


@pytest.mark.parametrize("value", [-12, 12, 1.5])
def test_range(rig, value):
    with pytest.raises(ValueError):
        rig[0].set_transpose(value)


def test_console_buttons_and_panic(tmp_path):
    from PySide6.QtWidgets import QLabel, QPushButton

    from tests.test_console_tab import close, make_window

    def populate(organ):
        organ.add_keyboard("Great", "Manual", "great")

    window, organ, midi = make_window(tmp_path, populate)
    try:
        window.tab_widget.setCurrentWidget(window.console_page)
        window._console_build()

        def find(kind, name):
            return window._console_scroll.findChild(kind, f"console-transpose-{name}")

        value = find(QLabel, "value")
        up, down = find(QPushButton, "up"), find(QPushButton, "down")
        assert value.text() == "0"
        up.click()
        assert value.text() == "+1" and midi.transpose == 1
        find(QPushButton, "reset").click()
        assert value.text() == "0" and midi.transpose == 0
        for _ in range(12):
            down.click()
        assert value.text() == "-11" and midi.transpose == -11
        assert not down.isEnabled() and up.isEnabled()
        window._panic_keyboards()
        assert midi.transpose == 0 and value.text() == "0"
        assert down.isEnabled()
    finally:
        close(window, midi)
