"""Swell depth and curve shape: model, service and profile data."""
import json

import pytest

from organizer.services.organ_service import OrganService


def _service(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    service.create_empty_profile("Swell")
    swell = service.add_controller("Swell", "Box", "pedal", 7)
    return service, swell


def _saved(tmp_path):
    data = json.loads((tmp_path / "organizer.json").read_text(encoding="utf-8"))
    return data["organizer"]["swells"][0]


def test_defaults_are_not_written(tmp_path):
    service, swell = _service(tmp_path)
    service.save()
    assert (swell.swell_depth_db, swell.swell_shape) == (12.0, "quadratic")
    assert "swell_depth_db" not in _saved(tmp_path)
    assert "swell_shape" not in _saved(tmp_path)


def test_set_swell_shape_is_clamped_and_saved_on_flush(tmp_path):
    service, swell = _service(tmp_path)
    service.set_swell_shape(swell.object_id, depth_db=99, shape="scurve")
    assert (swell.swell_depth_db, swell.swell_shape) == (48.0, "scurve")
    service.flush()
    assert _saved(tmp_path)["swell_depth_db"] == 48.0
    assert _saved(tmp_path)["swell_shape"] == "scurve"
    reloaded = OrganService(tmp_path / "organizer.json")
    again = reloaded.state.swells[0]
    assert (again.swell_depth_db, again.swell_shape) == (48.0, "scurve")


def test_unknown_shape_is_refused(tmp_path):
    service, swell = _service(tmp_path)
    with pytest.raises(ValueError):
        service.set_swell_shape(swell.object_id, shape="cubic")
    assert swell.swell_shape == "quadratic"


@pytest.mark.parametrize("extra", [
    {}, {"swell_depth_db": 99, "swell_shape": "cubic"},
    {"swell_depth_db": True, "swell_shape": 3}])
def test_old_or_bad_data_reads_as_the_defaults(extra):
    from organizer.models.serialization import _read_controller
    data = {"id": "a", "name": "Box", "device_id": "pedal", "cc": 7, "value": 0, **extra}
    item = _read_controller(data)
    assert (item.swell_depth_db, item.swell_shape) == (12.0, "quadratic")
