"""Keyboard registrations 1-5, the hand (0) and clear (X)."""
import pytest

from organizer.models import OrganState
from organizer.services.combination_controller import CombinationController
from organizer.services.organ_service import OrganService

CLEAR = 6


@pytest.fixture
def setup(tmp_path):
    organ = OrganService(tmp_path / "organizer.json")
    great = organ.add_keyboard("Great", "Manual", "great")
    swell = organ.add_keyboard("Swell", "Manual", "swell")
    first = organ.add_voice(great.object_id, "Principal").voice_id
    second = organ.add_voice(great.object_id, "Octave").voice_id
    other = organ.add_voice(swell.object_id, "Flute").voice_id
    organ.set_registration_voice(great.object_id, 2, second, True)
    return organ, great.object_id, swell.object_id, (first, second, other)


def sounding(organ):
    return {i for i, v in organ.state.voices.items() if v.is_enabled}


def keyboard(organ, keyboard_id):
    return next(k for k in organ.state.keyboards if k.object_id == keyboard_id)


def test_a_number_overrides_its_keyboard_only_and_the_hand_returns(setup):
    organ, great, _, (first, second, other) = setup
    organ.set_voice_enabled(first, True)
    organ.set_voice_enabled(other, True)

    organ.press_registration(great, 2)
    assert sounding(organ) == {second, other}

    organ.set_voice_enabled(first, False)  # the hand changes underneath
    assert sounding(organ) == {second, other}
    organ.press_registration(great, 0)
    assert sounding(organ) == {other}


def test_the_active_number_again_returns_to_the_hand(setup):
    organ, great, _, (first, _, _) = setup
    organ.set_voice_enabled(first, True)
    organ.press_registration(great, 2)
    organ.press_registration(great, 2)
    assert sounding(organ) == {first}
    assert keyboard(organ, great).registration is None


def test_x_returns_to_the_hand_and_clears_that_keyboard(setup):
    organ, great, _, (first, _, other) = setup
    organ.set_voice_enabled(first, True)
    organ.set_voice_enabled(other, True)
    organ.press_registration(great, 2)

    organ.press_registration(great, CLEAR)

    assert sounding(organ) == {other}
    assert not organ.state.voices[first].enabled


def test_x_leaves_crescendo_voices_sounding(setup):
    organ, great, _, (first, _, _) = setup
    organ.set_voice_enabled(first, True)
    organ.state.voices[first].crescendo_enabled = True
    organ.press_registration(great, CLEAR)
    assert not organ.state.voices[first].enabled
    assert sounding(organ) == {first}


def test_a_voice_on_two_keyboards_sounds_if_either_ticks_it(setup):
    organ, great, swell, (_, second, _) = setup
    organ.assign_voice(swell, second)
    organ.press_registration(swell, 1)  # ticks nothing
    organ.press_registration(great, 2)
    assert second in sounding(organ)


def test_the_last_pressed_wins_between_a_general_and_a_number(setup):
    organ, great, _, (first, second, _) = setup
    general = organ.create_general("One")
    organ.set_general_voice_state(general.general_id, first, True)

    organ.press_registration(great, 2)
    organ.set_general_active(general.general_id, True)
    assert sounding(organ) == {first}
    assert keyboard(organ, great).registration is None

    organ.press_registration(great, 2)
    assert sounding(organ) == {second}
    assert organ.active_general_id == general.general_id


def test_a_save_stores_the_hand_and_a_recall_changes_only_the_hand(setup):
    organ, great, _, (first, second, _) = setup
    organ.set_voice_enabled(first, True)
    organ.press_registration(great, 2)
    organ.save_combination(1)
    states = organ.combination_states(1).voice_states
    assert states[first] and not states[second]

    organ.set_voice_enabled(first, False)
    organ.set_combination_states(states, {})
    assert sounding(organ) == {second}
    organ.press_registration(great, 0)
    assert sounding(organ) == {first}


@pytest.mark.parametrize("action", ["reset", "cancel", "panic"])
def test_reset_cancel_and_panic_release(setup, action):
    organ, great, _, _ = setup
    organ.press_registration(great, 2)
    controller = CombinationController(organ)
    {"reset": controller.reset, "cancel": controller.cancel,
     "panic": organ.panic_reset_registers}[action]()
    assert keyboard(organ, great).registration is None
    assert sounding(organ) == set()


def test_the_ticks_are_saved_and_the_active_number_is_not(setup):
    organ, great, swell, (_, second, _) = setup
    organ.press_registration(great, 2)
    data = organ.state.to_dict()
    again = OrganState.from_dict(data)
    restored = next(k for k in again.keyboards if k.object_id == great)
    assert restored.registrations == {2: [second]}
    assert restored.registration is None
    records = {k["id"]: k for k in data["keyboards"]}
    assert "registrations" not in records[swell]  # written only when ticked


def test_a_removed_voice_leaves_no_tick(setup):
    organ, great, _, (_, second, _) = setup
    organ.remove_voice(great, second)
    assert keyboard(organ, great).registrations == {}


@pytest.mark.parametrize("number", [0, 6])
def test_only_one_to_five_are_ticked(setup, number):
    organ, great, _, (first, _, _) = setup
    with pytest.raises(ValueError):
        organ.set_registration_voice(great, number, first, True)
