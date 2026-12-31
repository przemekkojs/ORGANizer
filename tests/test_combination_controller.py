import pytest

from organizer.services.combination_controller import CombinationController
from organizer.services.organ_service import OrganService


@pytest.fixture
def setup(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    kb = service.add_keyboard("Great", "Manual", "great")
    voice = service.add_voice(kb.object_id, "Principal")
    calls = []
    controller = CombinationController(service, lambda v, c: calls.append((v, c)))
    return service, voice, controller, calls


def test_adjust_clamps_0_9999(setup):
    service, _, c, _ = setup
    c.adjust(-5, trigger=False)
    assert c.number == 0
    c.adjust(20000, trigger=False)
    assert c.number == 9999


@pytest.mark.parametrize("divisor,expected", [(10, 1230), (100, 1200), (1000, 1000), (0, 0)])
def test_truncate_divisors(setup, divisor, expected):
    _, _, c, _ = setup
    c.adjust(1234, trigger=False)
    c.truncate(divisor)
    assert c.number == expected


def test_digit_without_save_never_saves(setup):
    service, voice, c, _ = setup
    service.set_voice_enabled(voice.voice_id, True)
    before = dict(service.combination_states(3).voice_states)
    assert c.digit(3, allow_save=False) is False
    assert service.combination_states(3).voice_states == before
    assert c.number == 3


def test_digit_with_save_saves(setup):
    service, voice, c, _ = setup
    service.set_voice_enabled(voice.voice_id, True)
    assert c.digit(3, allow_save=True) is True
    assert service.combination_states(3).voice_states[voice.voice_id] is True


def test_digit_with_save_saves_into_selected_ten(setup):
    service, voice, c, _ = setup
    service.set_voice_enabled(voice.voice_id, True)
    c.adjust(1234, trigger=False)
    assert c.digit(7, allow_save=True) is True
    assert c.number == 1237
    assert service.combination_states(1237).voice_states[voice.voice_id] is True
    assert 7 not in service.state.combination_presets


def test_trigger_sets_active_and_applies_states(setup):
    _, _, c, calls = setup
    c.adjust(7, trigger=False)
    c.trigger()
    assert c.active == 7 and len(calls) == 1
    c.trigger_digit(2)
    assert c.number == 2 and c.active == 2


def test_mark_modified_clears_active(setup):
    _, _, c, _ = setup
    c.trigger()
    assert c.active == 0
    c.mark_modified()
    assert c.active is None


def test_cancel_selects_zero_and_leaves_nothing_on(setup):
    service, voice, c, _ = setup
    service.set_voice_enabled(voice.voice_id, True)
    c.digit(0, allow_save=True)  # a stored 0000 is not recalled
    general = service.create_general("Full")
    service.set_general_voice_state(general.general_id, voice.voice_id, True)
    service.set_general_active(general.general_id, True)
    c.adjust(55, trigger=False)

    c.cancel()

    assert c.number == 0 and c.active is None
    assert service.active_general_id is None
    assert not service.state.voices[voice.voice_id].is_enabled


def test_listeners_notified(setup):
    _, _, c, _ = setup
    seen = []
    c.add_listener(lambda: seen.append(1))
    c.adjust(1, trigger=False)
    c.reset()
    assert len(seen) >= 2
