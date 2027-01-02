"""The virtual keyboards widget and its place in the window."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from midi import MidiDriver  # noqa: E402
from organizer.models import OrganKeyboard  # noqa: E402
from organizer.ui.widgets.virtual_keyboards import (  # noqa: E402
    VirtualKeyboards, keyboard_spec, keyboard_specs)
from tests.test_cancelers_ui import _build, _close  # noqa: E402

LEFT = Qt.MouseButton.LeftButton


def _keyboard(object_id="g", kind="Manual", channel=1, **kwargs):
    return OrganKeyboard(object_id, object_id, kind, "", channel, **kwargs)


def _widget(*keyboards):
    QApplication.instance() or QApplication([])
    driver = MidiDriver(config_path=None)
    sent = []
    driver.add_virtual_note_listener(lambda c, n, on: sent.append((c, n, on)))
    widget = VirtualKeyboards(driver, shown=True)
    widget.set_keyboards(keyboard_specs(list(keyboards)))
    widget.resize(800, 400)
    widget.show()
    QApplication.processEvents()
    return widget, sent


def test_default_and_chosen_ranges():
    manual = keyboard_spec(_keyboard())
    pedal = keyboard_spec(_keyboard("p", "Pedal"))
    assert (manual.low, manual.high) == (36, 96)
    assert (pedal.low, pedal.high) == (36, 67)
    short = keyboard_spec(_keyboard(key_low=36, key_high=84, short_octave=True,
                                    split_enabled=True, split_key=60))
    assert (short.low, short.high, short.split) == (36, 84, 60)
    assert 37 in short.mute and 40 not in short.mute


def test_manuals_high_to_low_pedal_last():
    specs = keyboard_specs([
        _keyboard("p", "Pedal"), _keyboard("one", manual_rank=1),
        _keyboard("two", manual_rank=2)])
    assert [s.object_id for s in specs] == ["two", "one", "p"]


@pytest.mark.parametrize("keyboards", [(), (_keyboard("p", "Pedal"),)])
def test_no_keyboards_or_only_a_pedal_paint(keyboards):
    widget, _sent = _widget(*keyboards)
    widget.resize(700, 200)
    widget.grab()


def test_click_plays_and_releases():
    widget, sent = _widget(_keyboard())
    piano = widget.piano("g")
    for note in (60, 61):
        QTest.mousePress(piano, LEFT, pos=piano.key_center(note))
        assert widget.lit(1)[0] == {note}
        QTest.mouseRelease(piano, LEFT, pos=piano.key_center(note))
    assert sent == [(1, 60, True), (1, 60, False),
                    (1, 61, True), (1, 61, False)]


def test_hold_latches_and_turning_it_off_releases():
    widget, sent = _widget(_keyboard())
    piano = widget.piano("g")
    widget.hold_box.setChecked(True)
    for note in (60, 64, 60):
        QTest.mouseClick(piano, LEFT, pos=piano.key_center(note))
    assert sent == [(1, 60, True), (1, 64, True), (1, 60, False)]
    widget.hold_box.setChecked(False)
    assert sent[-1] == (1, 64, False)


def test_glissando():
    widget, sent = _widget(_keyboard())
    piano = widget.piano("g")
    QTest.mousePress(piano, LEFT, pos=piano.key_center(60))
    QTest.mouseMove(piano, piano.key_center(62))
    QTest.mouseMove(piano, QPoint(piano.width() + 50, 10))  # off the keyboard
    QTest.mouseRelease(piano, LEFT, pos=piano.key_center(62))
    assert sent == [(1, 60, True), (1, 60, False),
                    (1, 62, True), (1, 62, False)]


@pytest.mark.parametrize("action", [
    lambda w: w.show_box.setChecked(False),
    lambda w: w.reset(),
    lambda w: w.set_keyboards([keyboard_spec(_keyboard(channel=2))]),
])
def test_latched_keys_are_released(action):
    widget, sent = _widget(_keyboard())
    widget.hold_box.setChecked(True)
    piano = widget.piano("g")
    QTest.mouseClick(piano, LEFT, pos=piano.key_center(60))
    action(widget)
    assert sent == [(1, 60, True), (1, 60, False)]
    assert widget.lit(1) == (set(), set())


def test_coupled_keys_are_marked_apart():
    widget, _sent = _widget(_keyboard(), _keyboard("s", channel=2))
    widget._driver.set_keyboard_couplers([(1, 1, 0), (2, 1, 0), (2, 2, 0)])
    widget._driver.press_virtual_key(1, 60, True)
    assert widget.lit(1) == ({60}, set())
    assert widget.lit(2) == (set(), {60})


def test_in_the_window_without_a_device_with_couplers_and_panic(tmp_path):
    app, organ, midi, window, great, swell, *_rest = _build(tmp_path)
    try:
        swell.device_id = ""
        organ.set_keyboard_options(swell.object_id, short_octave=True)
        midi.sync_couplers_and_wait()
        sent = []
        midi.driver.add_virtual_note_listener(
            lambda c, n, on: sent.append((c, n, on)))
        window._refresh_non_ui()
        widget = window._virtual_keyboards
        widget.hold_box.setChecked(True)
        piano = widget.piano(swell.object_id)
        piano.resize(700, 64)
        QTest.mouseClick(piano, LEFT, pos=piano.key_center(40))
        assert sent == [(swell.channel, 36, True)]
        window._panic_keyboards()
        app.processEvents()
        assert widget.lit(swell.channel) == (set(), set())
        midi.driver.press_virtual_key(swell.channel, 60, True)
        assert sent[-1] == (swell.channel, 60, True)
        # A render keeps the one widget.
        window._render_all()
        app.processEvents()
        assert window._virtual_keyboards is widget
        assert window.keyboard_section.layout().indexOf(widget) >= 0
        assert great.object_id in {p.spec.object_id for p in widget.pianos()}
    finally:
        _close(window, midi)
