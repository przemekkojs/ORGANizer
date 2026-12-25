"""Divisionals: 8 per keyboard inside a general combination number."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

from organizer.models import OrganState, divisional_controls, midi_control_id  # noqa: E402
from organizer.services.organ_service import OrganService  # noqa: E402
from tests.test_console_tab import close, make_window  # noqa: E402


def populate(organ):
    great = organ.add_keyboard("Great", "Manual", "great")
    swell = organ.add_keyboard("Swell", "Manual", "swell")
    organ.add_voice(great.object_id, "Principal 8")
    organ.add_voice(great.object_id, "Octave 4")
    organ.add_voice(swell.object_id, "Flute 8")


@pytest.fixture
def organ(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    populate(service)
    return service


def _ids(service):
    great, swell = service.state.keyboards
    return great, swell, list(service.state.voices)


def test_recall_changes_only_that_keyboard(organ):
    great, swell, (principal, octave, flute) = _ids(organ)
    organ.set_voice_enabled(principal, True)
    organ.set_tremolo_enabled(great.object_id, True)
    organ.save_divisional(3, great.object_id, 0)
    organ.set_voice_enabled(principal, False)
    organ.set_voice_enabled(octave, True)
    organ.set_voice_enabled(flute, True)
    organ.set_tremolo_enabled(great.object_id, False)

    organ.recall_divisional(3, great.object_id, 0)

    states = {v: organ.state.voices[v].enabled for v in (principal, octave, flute)}
    assert states == {principal: True, octave: False, flute: True}
    assert organ.tremolo_enabled(great.object_id) is True


def test_empty_divisional_does_nothing(organ):
    great, _, (principal, _, _) = _ids(organ)
    organ.set_voice_enabled(principal, True)
    assert organ.recall_divisional(0, great.object_id, 1) is None
    assert organ.state.voices[principal].enabled is True


def test_general_save_keeps_divisionals_and_both_round_trip(tmp_path, organ):
    great, _, (principal, _, _) = _ids(organ)
    organ.set_voice_enabled(principal, True)
    organ.save_divisional(7, great.object_id, 7)
    organ.save_combination(7)
    organ.flush()

    restored = OrganService(tmp_path / "organizer.json")
    divisional = restored.state.combination_presets[7].divisionals[(great.object_id, 7)]
    assert divisional.voice_states[principal] is True
    again = OrganState.from_dict(restored.state.to_dict())
    assert again.combination_presets[7].divisionals == {(great.object_id, 7): divisional}


def test_divisional_survives_a_profile_and_combination_set(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    profile = service.create_profile("P")
    populate(service)
    great, _, (principal, _, _) = _ids(service)
    service.set_voice_enabled(principal, True)
    service.save_divisional(2, great.object_id, 0)
    service.autosave()

    other = OrganService(tmp_path / "organizer.json")
    other.load_profile(profile)
    assert (great.object_id, 0) in other.state.combination_presets[2].divisionals


@pytest.mark.parametrize("keyboard_index,index", [(0, -1), (0, 8)])
def test_index_out_of_range(organ, keyboard_index, index):
    keyboard = organ.state.keyboards[keyboard_index]
    with pytest.raises(ValueError):
        organ.save_divisional(0, keyboard.object_id, index)


def test_removing_voice_and_keyboard_prunes_divisionals(organ):
    great, swell, (principal, octave, flute) = _ids(organ)
    organ.save_divisional(1, great.object_id, 0)
    organ.save_divisional(1, swell.object_id, 0)
    organ.remove_voice(great.object_id, principal)
    presets = organ.state.combination_presets[1]
    assert principal not in presets.divisionals[(great.object_id, 0)].voice_states
    organ.remove_keyboard(swell.object_id)
    assert list(organ.state.combination_presets[1].divisionals) == [(great.object_id, 0)]


def test_divisionals_are_assignable(organ):
    great, swell, _ = _ids(organ)
    control_id = midi_control_id("divisional", swell.object_id, 4)
    assert divisional_controls(organ.state)[control_id] == "Swell: Divisional 5"
    assert organ.has_midi_control(control_id)


def test_console_buttons_store_with_set_and_recall(tmp_path):
    window, organ, midi = make_window(tmp_path, populate)
    try:
        window.tab_widget.setCurrentWidget(window.console_page)
        window._console_build()
        great, _, (principal, _, _) = _ids(organ)
        # No host to mirror the change here: apply it to the model at once.
        organ._request_change = lambda *args: False
        name = f"console-divisional-{great.object_id}-0"
        organ.set_voice_enabled(principal, True)
        window._set_combination_set_mode(True)
        window._console_scroll.findChild(object, name).click()
        assert window._combination_set_mode is False
        organ.set_voice_enabled(principal, False)
        window._console_scroll.findChild(object, name).click()
        assert organ.state.voices[principal].enabled is True
        # A MIDI piston does the same.
        organ.set_voice_enabled(principal, False)
        control_id = midi_control_id("divisional", great.object_id, 0)
        window._assignment_message_received("great", [0x90, 1, 127], True, [control_id])
        assert organ.state.voices[principal].enabled is True
    finally:
        close(window, midi)
