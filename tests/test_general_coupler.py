"""General Coupler: the coupling pyramid as a runtime flag over the couplers."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from organizer.models import midi_control_id, pyramid_keys  # noqa: E402
from organizer.services.midi_components.engine_adapter import (  # noqa: E402
    EngineAdapter,
    coupler_key,
)
from organizer.services.organ_service import OrganService  # noqa: E402
from tests.fakes import FakeEngine, qt_app  # noqa: E402


def _setup(tmp_path):
    qt_app()
    organ = OrganService(tmp_path / "organizer.json")
    one = organ.add_keyboard("I", "Manual", "one").object_id
    two = organ.add_keyboard("II", "Manual", "two").object_id
    pedal = organ.add_keyboard("P", "Pedal", "pedal").object_id
    engine = FakeEngine()
    engine.adapter = EngineAdapter(engine, organ)
    return organ, engine, one, two, pedal


def _coupler(organ, *key):
    return next(c for c in organ.state.couplers if c.key == key)


def _sent(engine):
    return len(engine.requests) + len(engine.unconfirmed)


def test_pyramid_keys(tmp_path):
    organ, _engine, one, two, pedal = _setup(tmp_path)
    assert pyramid_keys(organ.state.keyboards) == {
        (two, one, 0), (two, pedal, 0), (one, pedal, 0)}


def test_gc_sounds_without_changing_the_switches(tmp_path):
    organ, engine, one, two, _pedal = _setup(tmp_path)
    assert organ.set_general_coupler(True) is True
    assert organ.general_coupler_on is True
    coupler = _coupler(organ, two, one, 0)
    assert coupler.sounds and not coupler.is_enabled and not coupler.enabled
    assert (coupler_key(coupler), 1, {"host"}) in engine.unconfirmed
    # Already sounding unisons are not sent again.
    assert len(engine.unconfirmed) == 3
    organ.set_general_coupler(False)
    assert engine.unconfirmed[-1][1] == 0 and not coupler.sounds


def test_a_coupler_already_on_is_left_alone(tmp_path):
    organ, engine, one, two, _pedal = _setup(tmp_path)
    _coupler(organ, two, one, 0).enabled = True
    organ.set_general_coupler(True)
    organ.set_general_coupler(False)
    key = coupler_key(_coupler(organ, two, one, 0))
    assert key not in [item[0] for item in engine.unconfirmed]
    assert _coupler(organ, two, one, 0).sounds


def test_hand_off_under_gc_is_model_only(tmp_path):
    organ, engine, one, two, _pedal = _setup(tmp_path)
    coupler = _coupler(organ, two, one, 0)
    coupler.enabled = True
    organ.set_general_coupler(True)
    sent = _sent(engine)
    organ.set_coupler(two, one, 0, False)
    assert _sent(engine) == sent
    assert coupler.sounds and not coupler.enabled
    organ.set_general_coupler(False)
    assert (coupler_key(coupler), 0, {"host"}) in engine.unconfirmed


def test_c_switch_silences_gc(tmp_path):
    organ, engine, one, two, _pedal = _setup(tmp_path)
    organ.set_general_coupler(True)
    organ.set_group("couplers", "general", False)
    coupler = _coupler(organ, two, one, 0)
    assert not coupler.sounds
    assert engine.unconfirmed[-1][1] == 0


def test_combinations_ignore_gc(tmp_path):
    organ, engine, one, two, _pedal = _setup(tmp_path)
    organ.set_general_coupler(True)
    organ.save_combination(1)
    assert organ.combination_states(1).coupler_states[(two, one, 0)] is False
    sent = len(engine.requests)
    organ.set_combination_states({}, {(two, one, 0): True})
    assert len(engine.requests) == sent
    assert _coupler(organ, two, one, 0).enabled


def test_panic_turns_gc_off(tmp_path):
    organ, _engine, one, two, _pedal = _setup(tmp_path)
    organ.set_general_coupler(True)
    organ.panic_reset_registers()
    assert organ.general_coupler_on is False
    assert not _coupler(organ, two, one, 0).sounds


def test_external_off_is_answered_on_and_a_press_stays_off_the_host(tmp_path):
    organ, engine, one, two, _pedal = _setup(tmp_path)
    organ.set_general_coupler(True)
    coupler = _coupler(organ, two, one, 0)
    control_id = midi_control_id("coupler", *coupler.key)
    organ.apply_midi_change(control_id, 0, external=True)
    assert engine.unconfirmed[-1] == (coupler_key(coupler), 1, {"host"})
    engine.adapter._ensure_routes()
    assert engine.adapter._intercept_press(coupler_key(coupler), 0, "one") is True
    other = _coupler(organ, one, two, 0)  # not in the pyramid
    assert engine.adapter._intercept_press(coupler_key(other), 1, "one") is False


def test_new_hierarchy_and_a_new_manual_reach_the_host(tmp_path):
    organ, engine, one, two, _pedal = _setup(tmp_path)
    organ.set_general_coupler(True)
    engine.unconfirmed.clear()
    organ.set_manual_rank(one, 2)
    assert (coupler_key(_coupler(organ, one, two, 0)), 1, {"host"}) in engine.unconfirmed
    assert (coupler_key(_coupler(organ, two, one, 0)), 0, {"host"}) in engine.unconfirmed
    engine.unconfirmed.clear()
    three = organ.add_keyboard("III", "Manual", "three").object_id
    assert (coupler_key(_coupler(organ, three, one, 0)), 1, {"host"}) in engine.unconfirmed
