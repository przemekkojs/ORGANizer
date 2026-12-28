"""Playing aids that end: the driver, the host and the lamps must hear it."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from midi.messages import ControlKey  # noqa: E402
from organizer.models import (  # noqa: E402
    MidiControlAssignment,
    VoiceType,
    midi_control_id,
)
from tests.fakes import wait_until  # noqa: E402
from tests.test_console_tab import close, make_window  # noqa: E402
from tests.test_general_coupler import _setup  # noqa: E402


# -- the driver follows the model ------------------------------------------

@pytest.fixture
def env(tmp_path):
    def populate(organ):
        for name, device in (("I", "a"), ("II", "b"), ("III", "c")):
            organ.add_keyboard(name, "Manual", device)

    window, organ, midi = make_window(tmp_path, populate)
    window.show()
    assert wait_until(lambda: (QTest.qWait(10), midi._busy_kind is None)[1])
    yield window, organ, midi
    close(window, midi)


def _model_routes(organ):
    by_id = {k.object_id: k for k in organ.state.keyboards}
    return {
        (by_id[c.source_id].channel, by_id[c.destination_id].channel, c.octave_shift)
        for c in organ.state.couplers if c.sounds and c.mode == "all"
    }


def _driver_follows(organ, midi):
    return wait_until(lambda: (
        QTest.qWait(10),
        set(midi.driver._keyboard_couplers or ()) == _model_routes(organ))[1])


@pytest.mark.parametrize("action", ["reset", "cancel", "panic", "rank"])
def test_the_driver_drops_the_old_pyramid(env, action):
    window, organ, midi = env
    window._toggle_general_coupler()
    assert organ.general_coupler_on and _driver_follows(organ, midi)
    with_gc = set(midi.driver._keyboard_couplers)
    if action == "reset":
        window._combination_controller.reset()
    elif action == "cancel":
        window._combination_controller.cancel()
    elif action == "panic":
        window._panic_registers()
    else:
        window._change_manual_rank(organ.state.keyboards[0], 3)
    assert _model_routes(organ) != with_gc
    assert _driver_follows(organ, midi)


# -- the host and the lamps hear it -----------------------------------------

@pytest.mark.parametrize("action", ["load", "create"])
def test_another_profile_turns_the_pyramid_off_at_the_host(tmp_path, action):
    organ, engine, _one, _two, _pedal = _setup(tmp_path)
    first = organ.create_empty_profile("First")
    organ.create_empty_profile("Second")
    organ.add_keyboard("I", "Manual", "one")
    organ.add_keyboard("II", "Manual", "two")
    organ.set_general_coupler(True)
    on = [item for item in engine.unconfirmed if item[1] == 1]
    assert on
    if action == "load":
        organ.load_profile(first)
    else:
        organ.create_empty_profile("Next")
    for key, _value, targets in on:
        assert (key, 0, targets) in engine.unconfirmed


def _assigned(organ, control_id, note):
    organ.set_midi_assignment(
        control_id, MidiControlAssignment(3, note, ["controller-a"]))


def _offs(engine, note):
    return [item for item in engine.unconfirmed
            if item[1] == 0 and item[0] == ControlKey("note", 3, note)]


def test_releasing_sostenuto_puts_its_lamp_out(tmp_path):
    organ, engine, one, _two, _pedal = _setup(tmp_path)
    _assigned(organ, midi_control_id("sostenuto", one), 61)
    organ.set_sostenuto(one, True, confirmed=True)
    organ.release_sostenuto()
    assert len(_offs(engine, 61)) == 1
    organ.release_sostenuto()  # nothing held: nothing to say
    assert len(_offs(engine, 61)) == 1


def test_panic_puts_the_gc_lamp_out(tmp_path):
    organ, engine, _one, _two, _pedal = _setup(tmp_path)
    _assigned(organ, midi_control_id("general-coupler"), 62)
    organ.set_general_coupler(True, confirmed=True)
    organ.panic_reset_registers()
    assert len(_offs(engine, 62)) == 1


# -- only what really changes is requested ----------------------------------

def _with_reed(tmp_path):
    organ, engine, one, _two, _pedal = _setup(tmp_path)
    reed = organ.add_voice(one, "Trompet", VoiceType.REED, "8", anches=True)
    flute = organ.add_voice(one, "Flute", VoiceType.FLUTE, "8")
    return organ, engine, reed, flute


def test_a_canceller_under_a_piston_is_not_requested(tmp_path):
    organ, engine, reed, _flute = _with_reed(tmp_path)
    organ.set_piston("ff", True, confirmed=True)
    requested = len(engine.requests)
    organ.set_canceler("reed", "general", True, confirmed=True)
    assert not reed.is_enabled
    assert len(engine.requests) == requested
    organ.set_canceler("reed", "general", False, confirmed=True)
    assert reed.is_enabled
    assert len(engine.requests) == requested


@pytest.mark.parametrize("piston", [True, False])
def test_a_recall_over_a_piston_leaves_shared_stops_alone(tmp_path, piston):
    organ, engine, reed, flute = _with_reed(tmp_path)
    if piston:
        organ.set_piston("ff", True, confirmed=True)
    before = len(engine.requests)
    organ.set_combination_states({reed.voice_id: True, flute.voice_id: False}, {})
    # Voice controls only (channels 14/15): FF's couplers go off with it.
    new = [value for key, value, _previous in engine.requests[before:]
           if key.channel in (14, 15)]
    # reed: on in the preset (nothing to say under FF); flute: off (only under FF)
    assert new == ([0] if piston else [1])
