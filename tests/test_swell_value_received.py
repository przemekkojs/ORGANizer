"""Runtime flag: a swell's value is known only once something set it."""
import pytest

from organizer.services.organ_service import OrganService


class _Confirmer:
    """A change requester for which the pedal has a MIDI OUT."""

    def __init__(self, requests):
        self._requests = requests

    def confirmers_of(self, _control_id):
        return frozenset({"pedal"})

    def __call__(self, control_id, value, previous):
        self._requests.append((control_id, value, previous))
        return True


def _service(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    swell = service.add_controller("Swell", "Box", "pedal", 7)
    return service, swell


def test_value_received_starts_false_and_is_not_saved(tmp_path):
    service, swell = _service(tmp_path)
    assert swell.value_received is False
    service.set_value("Swell", swell.object_id, 10)
    assert "value_received" not in (tmp_path / "organizer.json").read_text()
    service.save()
    assert "value_received" not in (tmp_path / "organizer.json").read_text()


def test_set_value_marks_value_received(tmp_path):
    service, swell = _service(tmp_path)
    other = service.add_controller("Swell", "Other", "pedal", 8)
    master = service.add_general_swell("Master", "pedal", 11)
    service.assign_general_swell(master.object_id, swell.object_id, True)
    service.set_value("General Swell", master.object_id, 0)  # value unchanged
    assert master.value_received and swell.value_received
    assert other.value_received is False
    service.set_value("Swell", other.object_id, 5)
    assert other.value_received


def test_value_received_is_set_even_when_the_value_is_unchanged(tmp_path):
    service, swell = _service(tmp_path)
    assert service.update_from_midi("pedal", [0xB0, 7, 0]) == []
    assert swell.value_received


@pytest.mark.parametrize("has_midi_out", [False, True])
def test_unchanged_general_swell_value_marks_its_member_swells(
    tmp_path, has_midi_out
):
    service, swell = _service(tmp_path)
    other = service.add_controller("Swell", "Other", "pedal", 8)
    master = service.add_general_swell("Master", "pedal", 11)
    service.assign_general_swell(master.object_id, swell.object_id, True)
    requests = []
    if has_midi_out:
        service.set_change_requester(_Confirmer(requests))

    assert service.update_from_midi("pedal", [0xB0, 11, 0]) == []

    assert master.value_received and swell.value_received
    assert other.value_received is False
    assert requests == []


def test_profile_load_clears_value_received(tmp_path):
    service, swell = _service(tmp_path)
    profile_id = service.create_profile("P")
    service.set_value("Swell", swell.object_id, 3)
    service.save_profile()
    service.load_profile(profile_id)
    assert service.state.swells[0].value_received is False


def test_crescendo_config_load_keeps_value_received(tmp_path):
    service, swell = _service(tmp_path)
    service.create_profile("P")
    config_id = service.create_crescendo_config("Other")
    service.set_value("Swell", swell.object_id, 3)
    service.load_crescendo_config(config_id)
    assert service.state.swells[0].value_received is True
