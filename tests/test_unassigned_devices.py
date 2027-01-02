"""Keyboards and swells without a MIDI device (created from samples)."""
import json
import math

import pytest

from organizer.models import UNASSIGNED_DEVICE, is_assigned
from organizer.services.engine_mode_migration import migrate_legacy_engine_switch
from organizer.services.midi_service import MidiService
from organizer.services.organ_service import OrganService
from organizer.services.profile_store import ProfileStore
from tests.fakes import FakeRtMidi


def _service(tmp_path):
    return OrganService(tmp_path / "organizer.json")


def test_unassigned_keyboards_get_distinct_channels(tmp_path):
    organ = _service(tmp_path)
    keyboards = [
        organ.add_keyboard(f"K{i}", "Manual", UNASSIGNED_DEVICE) for i in range(3)
    ]
    assert [k.channel for k in keyboards] == [1, 2, 3]
    assert all(k.device_id == "" for k in keyboards)


def test_is_assigned():
    assert not is_assigned("") and is_assigned("Keys")


def test_unassigned_keyboard_round_trips_through_a_profile(tmp_path):
    organ = _service(tmp_path)
    organ.create_empty_profile("P")
    keyboard = organ.add_keyboard("K", "Manual", UNASSIGNED_DEVICE)
    swell = organ.add_controller("Swell", "Sw", UNASSIGNED_DEVICE, 11)
    organ.set_keyboard_swell(keyboard.object_id, swell.object_id)
    organ.save_profile()
    profile_id = organ.active_profile_id
    organ.create_empty_profile("Other")
    organ.load_profile(profile_id)
    loaded = organ.state.keyboards[0]
    assert loaded.device_id == "" and loaded.channel == keyboard.channel
    assert organ.state.swells[0].device_id == ""
    assert loaded.swell_id == organ.state.swells[0].object_id


def test_assign_device_to_unassigned_keyboard_takes_the_device_channel(tmp_path):
    organ = _service(tmp_path)
    organ.add_keyboard("A", "Manual", "Keys")
    b = organ.add_keyboard("B", "Manual", UNASSIGNED_DEVICE)
    assert b.channel == 2
    channel = organ.suggested_channel("Keys", b.object_id)
    assert channel == 1
    organ.assign_keyboard(b.object_id, "Keys", channel)
    assert b.channel == 1 and b.device_id == "Keys"


def test_assigning_unassigned_device_is_refused(tmp_path):
    organ = _service(tmp_path)
    b = organ.add_keyboard("B", "Manual", UNASSIGNED_DEVICE)
    with pytest.raises(ValueError):
        organ.assign_keyboard(b.object_id, UNASSIGNED_DEVICE, 3)


def test_combinations_still_need_a_device(tmp_path):
    organ = _service(tmp_path)
    with pytest.raises(ValueError):
        organ.add_controller("Combinations", "C", UNASSIGNED_DEVICE, 1)


def test_crescendo_may_be_created_without_a_device(tmp_path):
    organ = _service(tmp_path)
    crescendo = organ.add_controller("Crescendo", "C", UNASSIGNED_DEVICE, 1)
    assert crescendo.device_id == ""


def test_tremolo_rate_round_trip_and_clamp(tmp_path):
    organ = _service(tmp_path)
    organ.create_empty_profile("P")
    kb = organ.add_keyboard("K", "Manual", UNASSIGNED_DEVICE)
    organ.set_tremolo_rate(kb.object_id, 6.2)
    data = organ.state.to_dict()
    assert data["tremolos"][0]["rate_hz"] == 6.2
    with pytest.raises(ValueError):
        organ.set_tremolo_rate(kb.object_id, 99)

    def load(rate):
        data["tremolos"][0]["rate_hz"] = rate
        return type(organ.state).from_dict(json.loads(json.dumps(data, allow_nan=True)))

    assert load(99).tremolos[kb.object_id].rate_hz == 15.0
    assert load("x").tremolos[kb.object_id].rate_hz is None
    assert load(math.nan).tremolos[kb.object_id].rate_hz is None
    organ.set_tremolo_rate(kb.object_id, None)
    assert "rate_hz" not in organ.state.to_dict()["tremolos"][0]


def test_midi_service_ignores_unassigned_devices(tmp_path):
    organ = _service(tmp_path)
    organ.add_keyboard("K", "Manual", UNASSIGNED_DEVICE)
    organ.add_controller("Swell", "Sw", UNASSIGNED_DEVICE, 11)
    rtmidi = FakeRtMidi(["Keys"])
    service = MidiService(organ, rtmidi_module=rtmidi)
    errors = []
    service.error_occurred.connect(errors.append)
    try:
        assert service._assigned_device_ids() == set()
        assert service._cc_controller_device_ids() == set()
        service._endpoints._register_assigned_devices()
        assert "" not in {d.device_id for d in service.driver.devices}
        assert service.suggested_channel("") == 2
        assert errors == []
    finally:
        service.shutdown()


def test_profile_version_and_older_versions_load(tmp_path):
    assert ProfileStore.VERSION == 20
    assert ProfileStore.SUPPORTED_VERSIONS == (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20)


def test_migration_accepts_v5_and_never_downgrades(tmp_path):
    organ = _service(tmp_path)
    organ.create_empty_profile("P")
    organ.save_profile()
    directory = tmp_path / "profiles"
    store = organ.profile_store
    files = list(store.directory.glob("*.json")) if hasattr(store, "directory") else []
    (tmp_path / "sound-engine.json").write_text(
        json.dumps({"enabled": False}), encoding="utf-8"
    )
    profiles_dir = getattr(store, "directory", None) or getattr(store, "root", None)
    migrate_legacy_engine_switch(
        profiles_dir, tmp_path / "organizer.json", tmp_path / "sound-engine.json"
    )
    versions = {
        json.loads(p.read_text(encoding="utf-8")).get("version")
        for p in profiles_dir.glob("*.json")
    }
    assert ProfileStore.VERSION in versions and not versions & {3, 4, 5}


def test_send_cc_to_an_unassigned_swell_is_ignored(tmp_path):
    organ = _service(tmp_path)
    service = MidiService(organ, rtmidi_module=FakeRtMidi(["Keys"]))
    try:
        service.send_cc(UNASSIGNED_DEVICE, 11, 64)
        assert service._send_queue.empty()
    finally:
        service.shutdown()


def test_general_swell_and_crescendo_need_a_device_in_the_service(tmp_path):
    organ = _service(tmp_path)
    with pytest.raises(ValueError):
        organ.add_general_swell("G", UNASSIGNED_DEVICE, 11)
    swell = organ.add_general_swell("G", "Keys", 11)
    with pytest.raises(ValueError):
        organ.update_controller("General Swell", swell.object_id, device_id="")
    plain = organ.add_controller("Swell", "S", "Keys", 11)
    organ.update_controller("Swell", plain.object_id, device_id="")  # allowed


def test_tremolo_depth_round_trip_and_clamp(tmp_path):
    organ = _service(tmp_path)
    organ.create_empty_profile("P")
    kb = organ.add_keyboard("K", "Manual", UNASSIGNED_DEVICE)
    organ.set_tremolo_depth(kb.object_id, 25)
    data = organ.state.to_dict()
    assert data["tremolos"][0]["depth_cents"] == 25.0
    for bad in (0, 101, True, math.nan):
        with pytest.raises(ValueError):
            organ.set_tremolo_depth(kb.object_id, bad)

    def load(depth):
        data["tremolos"][0]["depth_cents"] = depth
        return type(organ.state).from_dict(json.loads(json.dumps(data, allow_nan=True)))

    assert load(500).tremolos[kb.object_id].depth_cents == 100.0
    assert load(0).tremolos[kb.object_id].depth_cents == 1.0
    assert load("x").tremolos[kb.object_id].depth_cents is None
    assert load(math.nan).tremolos[kb.object_id].depth_cents is None
    assert load(10**400).tremolos[kb.object_id].depth_cents is None
    organ.set_tremolo_depth(kb.object_id, None)
    assert "depth_cents" not in organ.state.to_dict()["tremolos"][0]


def test_tremolo_depth_survives_closing(tmp_path):
    organ = _service(tmp_path)
    organ.create_empty_profile("P")
    kb = organ.add_keyboard("K", "Manual", UNASSIGNED_DEVICE)
    organ.set_tremolo_depth(kb.object_id, 25)
    organ.flush()
    assert _service(tmp_path).state.tremolos[kb.object_id].depth_cents == 25.0
