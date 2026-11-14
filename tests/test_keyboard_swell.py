"""A keyboard can be linked to one swell (shown in its Console header)."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from organizer.models import OrganState
from organizer.services.organ_service import OrganService


def _organ(tmp_path):
    organ = OrganService(tmp_path / "organizer.json")
    first = organ.add_keyboard("Great", "Manual", "great-device")
    second = organ.add_keyboard("Swell", "Manual", "swell-device")
    swell_a = organ.add_controller("Swell", "Swell A", "great-device")
    swell_b = organ.add_controller("Swell", "Swell B", "swell-device")
    return organ, first, second, swell_a, swell_b


def test_swell_id_round_trips(tmp_path):
    organ, first, _second, swell_a, _swell_b = _organ(tmp_path)
    organ.set_keyboard_swell(first.object_id, swell_a.object_id)
    data = organ.state.to_dict()
    by_id = {item["id"]: item for item in data["keyboards"]}
    assert by_id[first.object_id]["swell_id"] == swell_a.object_id
    loaded = OrganState.from_dict(data)
    assert loaded.keyboards[0].swell_id == swell_a.object_id
    assert loaded.keyboards[1].swell_id is None


def test_missing_swell_id_key_means_none(tmp_path):
    organ, first, *_ = _organ(tmp_path)
    data = organ.state.to_dict()
    assert "swell_id" not in data["keyboards"][0]
    assert OrganState.from_dict(data).keyboards[0].swell_id is None


def test_unknown_swell_id_is_dropped_on_load(tmp_path):
    organ, first, *_ = _organ(tmp_path)
    data = organ.state.to_dict()
    data["keyboards"][0]["swell_id"] = "no-such-swell"
    assert OrganState.from_dict(data).keyboards[0].swell_id is None


def test_set_keyboard_swell_is_exclusive(tmp_path):
    organ, first, second, swell_a, _swell_b = _organ(tmp_path)
    organ.set_keyboard_swell(first.object_id, swell_a.object_id)
    organ.set_keyboard_swell(second.object_id, swell_a.object_id)
    assert first.swell_id is None
    assert second.swell_id == swell_a.object_id


def test_set_keyboard_swell_can_clear(tmp_path):
    organ, first, _second, swell_a, _swell_b = _organ(tmp_path)
    organ.set_keyboard_swell(first.object_id, swell_a.object_id)
    organ.set_keyboard_swell(first.object_id, None)
    assert first.swell_id is None


def test_set_keyboard_swell_rejects_unknown_ids(tmp_path):
    organ, first, _second, swell_a, _swell_b = _organ(tmp_path)
    with pytest.raises(ValueError):
        organ.set_keyboard_swell("missing", swell_a.object_id)
    with pytest.raises(ValueError):
        organ.set_keyboard_swell(first.object_id, "missing")


def test_removing_swell_clears_assignment(tmp_path):
    organ, first, _second, swell_a, _swell_b = _organ(tmp_path)
    organ.set_keyboard_swell(first.object_id, swell_a.object_id)
    organ.remove_controller("Swell", swell_a.object_id)
    assert first.swell_id is None


def test_duplicate_swell_id_on_load_keeps_the_first_keyboard(tmp_path):
    organ, first, second, swell_a, _swell_b = _organ(tmp_path)
    data = organ.state.to_dict()
    data["keyboards"][0]["swell_id"] = swell_a.object_id
    data["keyboards"][1]["swell_id"] = swell_a.object_id
    loaded = OrganState.from_dict(data)
    assert loaded.keyboards[0].swell_id == swell_a.object_id
    assert loaded.keyboards[1].swell_id is None
