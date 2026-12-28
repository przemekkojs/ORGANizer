"""Sostenuto in the app: state, Console tiles, resets and MIDI assignment."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QPushButton, QWidget  # noqa: E402

from organizer.models import (  # noqa: E402
    KeyboardInput,
    MidiControlAssignment,
    midi_control_id,
)
from organizer.ui.main_window import MainWindow  # noqa: E402
from organizer.ui.widgets.console_toggle import GroupSwitchTile  # noqa: E402
from tests.fakes import wait_until  # noqa: E402
from tests.test_console_tab import close, make_window  # noqa: E402
from tests.test_midi_assignments import _controller_setup, _settle  # noqa: E402


@pytest.fixture
def env(tmp_path):
    def populate(organ):
        for name, device in (("Great", "a"), ("Swell", "b"), ("Positive", "c")):
            organ.add_keyboard(name, "Manual", device)

    window, organ, midi = make_window(tmp_path, populate)
    window.resize(1500, 900)
    window.tab_widget.setCurrentWidget(window.console_page)
    window._console_build()
    window.show()
    QTest.qWait(50)
    # A rescan that ends later would (rightly) release Sostenuto.
    assert wait_until(lambda: (QTest.qWait(10), midi._busy_kind is None)[1])
    yield window, organ, midi
    close(window, midi)


def _tile(root, keyboard_id):
    return root.findChildren(
        GroupSwitchTile, f"console-sostenuto-{keyboard_id}")[-1]


def _engaged(window, organ, midi):
    keyboard = organ.state.keyboards[0]
    _tile(window, keyboard.object_id).click()
    QTest.qWait(50)
    assert keyboard.sostenuto_on
    assert midi.driver._sostenuto == {keyboard.channel}
    return keyboard


def _off(organ, midi):
    midi.sync_couplers_and_wait()
    assert not any(k.sostenuto_on for k in organ.state.keyboards)
    assert midi.driver._sostenuto == set()


def test_the_tile_stands_apart_after_octaves_and_drives_the_driver(env):
    window, organ, midi = env
    keyboard = _engaged(window, organ, midi)
    kid = keyboard.object_id
    tile = _tile(window, kid)
    assert tile.text() == "S" and tile.isChecked()
    row = window.findChildren(QWidget, f"console-cancelers-{kid}")[-1]

    def x(name):
        return row.findChild(GroupSwitchTile, name).x()

    step = x("console-canceler-octaves") - x("console-canceler-couplers")
    assert tile.x() - x("console-canceler-octaves") >= step + 8
    tile.click()
    QTest.qWait(50)
    assert not keyboard.sostenuto_on and midi.driver._sostenuto == set()


@pytest.mark.parametrize("action", [
    "panic_registers", "panic_keyboards", "rescan", "inputs", "device", "profile",
])
def test_resets_turn_sostenuto_off(env, action):
    window, organ, midi = env
    keyboard = _engaged(window, organ, midi)
    kid = keyboard.object_id
    if action == "panic_registers":
        midi.panic_registers()
    elif action == "panic_keyboards":
        midi.panic_keyboards()
    elif action == "rescan":
        midi._job_completed("rescan", None, None)
    elif action == "inputs":
        organ.set_keyboard_inputs(kid, [KeyboardInput("a", None, 36, 59)])
    elif action == "device":
        organ.assign_keyboard(kid, "d", keyboard.channel)
    else:
        first = organ.active_profile_id
        organ.create_empty_profile("Other")
        organ.load_profile(first)
    _off(organ, midi)


def test_keyboards_of_one_device_move_together(env):
    _window, organ, _midi = env
    first, second = organ.state.keyboards[:2]
    organ.assign_keyboard(second.object_id, "a", first.channel)
    assert organ.set_sostenuto(first.object_id, True)
    assert second.sostenuto_on
    assert organ.set_sostenuto(second.object_id, False)
    assert not first.sostenuto_on


def test_the_second_console_has_the_tile_and_state(env):
    window, organ, midi = env
    window._set_second_console(True)
    view = window.second_console.view
    QTest.qWait(50)
    keyboard = organ.state.keyboards[0]
    _tile(window, keyboard.object_id).click()
    QTest.qWait(50)
    roots = [r for r in (window, view) if r.findChildren(
        GroupSwitchTile, f"console-sostenuto-{keyboard.object_id}")]
    assert all(_tile(r, keyboard.object_id).isChecked() for r in roots)
    other = organ.state.keyboards[-1]
    assert _tile(view, other.object_id).text() == "S"


def test_a_narrow_console_clips_no_tile(env):
    window, organ, _midi = env
    window.resize(900, 800)
    QTest.qWait(50)
    for keyboard in organ.state.keyboards:
        tile = _tile(window, keyboard.object_id)
        row = tile.parentWidget()
        assert tile.x() + tile.width() <= row.width()
        assert row.width() <= row.parentWidget().width()


def test_the_generals_tab_assigns_it(env):
    window, organ, _midi = env
    window._render_generals()
    keyboard = organ.state.keyboards[0]
    button = window.findChildren(
        QPushButton, f"piston-assign-sostenuto-{keyboard.object_id}")[-1]
    button.click()
    assert keyboard.sostenuto_on


def test_a_device_without_output_toggles_it(tmp_path):
    setup = _controller_setup(tmp_path, names=("a",), with_output=False)
    try:
        setup.window._refresh = lambda *panels: None
        setup.window._control_panels = MainWindow._control_panels
        setup.organ.add_keyboard("Great", "Manual", "controller-a")
        keyboard = setup.organ.state.keyboards[-1]
        control = midi_control_id("sostenuto", keyboard.object_id)
        assert control in setup.organ._midi_assignments.midi_control_ids()
        setup.organ.set_midi_assignment(
            control, MidiControlAssignment(3, 61, ["controller-a"]))
        setup.connect()
        setup.midi.refresh_engine_routes()
        _settle(setup.app, 0.1)
        for message, expected in (([0x92, 61, 100], True), ([0x82, 61, 0], False)):
            setup.devices["a"].input_endpoint._port.fire(message)
            _settle(setup.app)
            setup.midi.poll_messages()
            _settle(setup.app)
            assert keyboard.sostenuto_on is expected
            assert setup.organ.midi_control_states()[control] is expected
    finally:
        setup.midi.shutdown()


def test_playback_is_not_sustained(env):
    window, organ, midi = env
    keyboard = _engaged(window, organ, midi)
    organ.set_general_coupler(True)
    midi.sync_couplers_and_wait()
    heard = []
    remove = midi.driver.add_virtual_note_listener(
        lambda channel, note, on: heard.append((channel, note, on)))
    for command, velocity in ((0x90, 64), (0x80, 0)):
        midi.driver.play_keyboard_message(
            [command | (keyboard.channel - 1), 60, velocity])
    remove()
    assert heard == [(keyboard.channel, 60, True), (keyboard.channel, 60, False)]
