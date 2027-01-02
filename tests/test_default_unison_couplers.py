"""Same-keyboard unison couplers (I/I, II/II, P/P) are ON by default.

Without one, no channel-coupler route targets that keyboard and it falls
silent (``midi.couplers._held_outputs`` returns nothing). Generals, Cancel
and empty combination slots must therefore seed them ON, never OFF, while
an explicitly stored state (False included) is respected.
"""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from organizer.services.combination_controller import CombinationController
from organizer.services.organ_service import OrganService


def is_default_on_coupler(key):
    if len(key) != 3:  # bass and melody couplers, "I B" / "I M" too: off
        return False
    source_id, destination_id, octave_shift = key
    return source_id == destination_id and octave_shift == 0


def _organ(tmp_path, keyboards=("Great", "Swell")):
    organ = OrganService(tmp_path / "organizer.json")
    for name in keyboards:
        organ.add_keyboard(name, "Manual", f"{name.lower()}-device")
    return organ


def _unison_keys(organ):
    return {c.key for c in organ.state.couplers if c.source_id == c.destination_id
            and c.octave_shift == 0 and c.mode == "all"}


def _every_keyboard_is_targeted(organ):
    targeted = {c.destination_id for c in organ.state.couplers if c.is_enabled}
    return all(kb.object_id in targeted for kb in organ.state.keyboards)


def test_predicate_matches_same_keyboard_unison_only():
    from organizer.models import is_default_on_coupler as predicate

    assert predicate(("a", "a", 0))
    assert not predicate(("a", "a", 12))
    assert not predicate(("a", "b", 0))


def test_new_general_seeds_unisons_on_and_keyboards_keep_sounding(tmp_path):
    organ = _organ(tmp_path)
    general = organ.create_general("Tutti")
    for key, state in general.coupler_states.items():
        assert state is is_default_on_coupler(key), key
    organ.set_general_active(general.general_id, True)
    for coupler in organ.state.couplers:
        assert coupler.is_enabled is is_default_on_coupler(coupler.key)
    assert _every_keyboard_is_targeted(organ)


def test_new_keyboard_adds_unison_on_to_existing_general(tmp_path):
    organ = _organ(tmp_path, keyboards=("Great",))
    general = organ.create_general("Tutti")
    pedal = organ.add_keyboard("Pedal", "Pedal", "pedal-device")
    new_unison = (pedal.object_id, pedal.object_id, 0)
    assert general.coupler_states[new_unison] is True
    great = organ.state.keyboards[0].object_id
    assert general.coupler_states[(great, pedal.object_id, 0)] is False
    assert general.coupler_states[(pedal.object_id, pedal.object_id, 12)] is False


def test_stored_false_unison_in_general_stays_false(tmp_path):
    organ = _organ(tmp_path, keyboards=("Great",))
    general = organ.create_general("Tutti")
    key = next(iter(_unison_keys(organ)))
    organ.set_general_coupler_state(general.general_id, key, False)
    organ.add_keyboard("Swell", "Manual", "swell-device")  # re-syncs routes
    assert general.coupler_states[key] is False


def test_empty_slot_reads_unisons_on_others_off(tmp_path):
    organ = _organ(tmp_path)
    preset = organ.combination_states(77)
    for key, state in preset.coupler_states.items():
        assert state is is_default_on_coupler(key), key


def test_missing_key_in_stored_slot_defaults_on_for_unison_only(tmp_path):
    organ = _organ(tmp_path, keyboards=("Great",))
    great = organ.state.keyboards[0].object_id
    unison = (great, great, 0)
    for coupler in organ.state.couplers:
        coupler.enabled = False
    organ.save_combination(5)
    assert organ.state.combination_presets[5].coupler_states[unison] is False
    pedal = organ.add_keyboard("Pedal", "Pedal", "pedal-device")
    preset = organ.combination_states(5)
    assert preset.coupler_states[unison] is False  # stored False stays False
    assert preset.coupler_states[(pedal.object_id, pedal.object_id, 0)] is True
    assert preset.coupler_states[(great, pedal.object_id, 0)] is False


def test_empty_slot_recall_keeps_keyboards_sounding(tmp_path):
    organ = _organ(tmp_path)
    controller = CombinationController(organ)
    controller.trigger_digit(3)
    for coupler in organ.state.couplers:
        assert coupler.enabled is is_default_on_coupler(coupler.key)
    assert _every_keyboard_is_targeted(organ)


def test_cancel_keeps_unisons_on_and_others_off(tmp_path):
    organ = _organ(tmp_path)
    for coupler in organ.state.couplers:
        coupler.enabled = True
    controller = CombinationController(organ)
    assert controller.reset() is True
    for coupler in organ.state.couplers:
        assert coupler.enabled is is_default_on_coupler(coupler.key)
    assert _every_keyboard_is_targeted(organ)
