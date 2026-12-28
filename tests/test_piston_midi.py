"""MIDI assignment of the pistons, the General Coupler and Random Voices."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from organizer.models import (  # noqa: E402
    PISTONS,
    MidiControlAssignment,
    is_button_control,
    midi_control_id,
    random_control_id,
)
from organizer.ui.main_window import MainWindow  # noqa: E402
from tests.fakes import wait_until  # noqa: E402
from tests.test_midi_assignments import _controller_setup, _settle  # noqa: E402

PISTON = midi_control_id("piston", "tt")
GC = midi_control_id("general-coupler")


def _setup(tmp_path, **kwargs):
    setup = _controller_setup(tmp_path, names=("a",), **kwargs)
    window = setup.window
    window._refresh = lambda *panels: None
    window._control_panels = MainWindow._control_panels
    setup.randomized = []
    window._random_voices = lambda: setup.randomized.append(True)
    for control_id, note in ((PISTON, 61), (GC, 62), (random_control_id(), 63)):
        setup.organ.set_midi_assignment(
            control_id, MidiControlAssignment(3, note, ["controller-a"]))
    setup.connect()
    # The app builds the engine routes on every refresh; the harness does not.
    setup.midi.refresh_engine_routes()
    _settle(setup.app, 0.1)  # a press right after connect can be lost

    def fire(message):
        setup.devices["a"].input_endpoint._port.fire(message)
        _settle(setup.app)
        setup.midi.poll_messages()
        _settle(setup.app)

    setup.fire = fire
    return setup


def test_the_controls_are_assignable(tmp_path):
    setup = _controller_setup(tmp_path)
    try:
        ids = setup.organ._midi_assignments.midi_control_ids()
        for name in PISTONS:
            assert midi_control_id("piston", name) in ids
        assert {GC, random_control_id()} <= ids
        assert is_button_control(random_control_id())
        assert not is_button_control(PISTON) and not is_button_control(GC)
        states = setup.organ.midi_control_states()
        assert states[PISTON] is False and states[GC] is False
    finally:
        setup.midi.shutdown()


def test_a_device_without_output_engages_and_releases(tmp_path):
    setup = _setup(tmp_path, with_output=False)
    try:
        setup.fire([0x92, 61, 100])
        assert setup.organ.active_piston == "tt"
        setup.fire([0x82, 61, 0])
        assert setup.organ.active_piston is None
        setup.fire([0x92, 62, 100])
        assert setup.organ.general_coupler_on
        setup.fire([0x82, 62, 0])
        assert not setup.organ.general_coupler_on
        setup.fire([0x92, 63, 100])
        setup.fire([0x82, 63, 0])
        assert setup.randomized == [True]
    finally:
        setup.midi.shutdown()


def test_a_confirming_device_decides(tmp_path):
    setup = _setup(tmp_path)
    try:
        assert setup.organ.set_piston("tt", True) is False
        assert setup.organ.active_piston is None
        setup.fire([0x92, 61, 127])  # the mirror
        assert setup.organ.active_piston == "tt"
        assert setup.organ.set_general_coupler(True) is False
        _settle(setup.app, 1.3)  # no mirror: timed out
        assert not setup.organ.general_coupler_on
    finally:
        setup.midi.shutdown()


def test_the_replaced_piston_is_switched_off_on_its_device(tmp_path):
    setup = _setup(tmp_path)
    try:
        setup.fire([0x92, 61, 100])
        assert wait_until(lambda: setup.organ.active_piston == "tt")
        setup.organ.trigger_general(setup.general.general_id)
        assert setup.organ.active_piston is None
        sent = setup.devices["a"].output_endpoint._port.sent
        assert wait_until(lambda: [0x82, 61, 0] in sent)
    finally:
        setup.midi.shutdown()


def test_an_assignment_on_a_piston_survives_a_reload(tmp_path):
    setup = _controller_setup(tmp_path)
    try:
        organ = setup.organ
        profile_id = organ.create_profile("House")
        organ.set_midi_assignment(
            PISTON, MidiControlAssignment(4, 72, ["controller-a"]))
        organ.save_profile()
        organ.load_profile(profile_id)
        assert organ.state.midi_assignments[PISTON].note == 72
    finally:
        setup.midi.shutdown()


def test_the_generals_tab_card_operates_the_controls(tmp_path):
    from PySide6.QtWidgets import QPushButton

    from tests.test_console_tab import close, make_window

    window, organ, midi = make_window(
        tmp_path, lambda organ: organ.add_keyboard("I", "Manual", "d"))
    try:
        window.tab_widget.setCurrentWidget(window.generals_section.parentWidget())
        window._render_all()

        def button(name):
            return window.findChildren(QPushButton, f"piston-assign-{name}")[-1]

        button("tt").click()
        assert organ.active_piston == "tt"
        button("tt").click()
        assert organ.active_piston is None
        button("gc").click()
        assert organ.general_coupler_on
        button("rv").click()
        assert not organ.general_coupler_on
    finally:
        close(window, midi)
