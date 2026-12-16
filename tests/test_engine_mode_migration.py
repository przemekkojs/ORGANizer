"""One-time migration of the global engine switch into the profiles."""
import json
from pathlib import Path

from organizer.services.engine_mode_migration import migrate_legacy_engine_switch
from organizer.services.organ_service import OrganService
from organizer.services.profile_store import ProfileStore


def _slots():
    return [{"number": n, "voice_states": [], "coupler_states": []}
            for n in range(ProfileStore.COMBINATION_COUNT)]


def _profile(tmp_path, name, state=None, version=2) -> Path:
    store = ProfileStore(tmp_path / "profiles")
    profile_id = f"{sum(name.encode()):032x}"
    store.save_profile(
        profile_id, name, dict(state or {}),
        [{"config_id": "c" * 32, "name": "Default", "slots": _slots()}], "c" * 32,
        [{"config_id": "d" * 32, "name": "Default", "stages": []}], "d" * 32, [],
    )
    path = tmp_path / "profiles" / f"{name}.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["version"] = version
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _switch(tmp_path, enabled) -> Path:
    path = tmp_path / "sound-engine.json"
    path.write_text(json.dumps({"enabled": enabled, "buffer_size": 256}), encoding="utf-8")
    return path


def _migrate(tmp_path):
    return migrate_legacy_engine_switch(
        tmp_path / "profiles", tmp_path / "organizer.json",
        tmp_path / "sound-engine.json")


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _tree(tmp_path):
    return {p.relative_to(tmp_path).as_posix(): p.read_bytes()
            for p in tmp_path.rglob("*") if p.is_file()}


def test_legacy_off_writes_off_into_profiles_and_bumps_version(tmp_path):
    paths = [_profile(tmp_path, "One"), _profile(tmp_path, "Two", version=1)]
    switch = _switch(tmp_path, False)
    assert _migrate(tmp_path) == []
    for path in paths:
        assert _read(path)["state"]["engine_mode"] == "off"
        assert _read(path)["version"] == 3
    assert _read(switch) == {"buffer_size": 256}


def test_profile_saved_by_this_build_keeps_its_mode(tmp_path):
    # Version 3 omits the default mode: a retry must not switch it off again.
    path = _profile(tmp_path, "One", version=3)
    switch = _switch(tmp_path, False)
    before = path.read_bytes()
    assert _migrate(tmp_path) == []
    assert path.read_bytes() == before
    assert _read(switch) == {"buffer_size": 256}


def test_legacy_on_changes_no_profile(tmp_path):
    path = _profile(tmp_path, "One")
    switch = _switch(tmp_path, True)
    before = path.read_bytes()
    assert _migrate(tmp_path) == []
    assert path.read_bytes() == before
    assert _read(switch) == {"buffer_size": 256}
    assert not (tmp_path / "organizer.json").exists()


def test_migration_keeps_an_explicit_mode(tmp_path):
    path = _profile(tmp_path, "One", {"engine_mode": "synth"})
    _switch(tmp_path, False)
    before = path.read_bytes()
    assert _migrate(tmp_path) == []
    assert path.read_bytes() == before


def test_migration_is_idempotent(tmp_path):
    _profile(tmp_path, "One")
    _switch(tmp_path, False)
    assert _migrate(tmp_path) == []
    after = _tree(tmp_path)
    assert _migrate(tmp_path) == []
    assert _tree(tmp_path) == after


def test_unreadable_profile_is_reported_and_skipped(tmp_path):
    good = _profile(tmp_path, "Good")
    (tmp_path / "profiles" / "Bad.json").write_text("{", encoding="utf-8")
    switch = _switch(tmp_path, False)
    errors = _migrate(tmp_path)
    assert len(errors) == 1 and errors[0].startswith("Bad.json: ")
    assert _read(good)["state"]["engine_mode"] == "off"
    assert _read(switch)["enabled"] is False


def test_related_files_and_last_used_are_untouched(tmp_path):
    _profile(tmp_path, "One")
    profiles = tmp_path / "profiles"
    ProfileStore(profiles).set_last_used_profile("a" * 32)
    others = [p for p in profiles.iterdir() if p.name != "One.json"]
    assert len(others) == 3
    before = [p.read_bytes() for p in others]
    _switch(tmp_path, False)
    assert _migrate(tmp_path) == []
    assert [p.read_bytes() for p in others] == before


def test_legacy_off_without_profiles_sets_the_organizer_state(tmp_path):
    _switch(tmp_path, False)
    service = OrganService(tmp_path / "organizer.json")
    assert service.state.engine_mode == "off"
    assert _read(tmp_path / "organizer.json")["organizer"] == {"engine_mode": "off"}


def test_no_settings_file_is_a_noop(tmp_path):
    path = _profile(tmp_path, "One")
    before = path.read_bytes()
    assert _migrate(tmp_path) == []
    assert path.read_bytes() == before
    assert not (tmp_path / "organizer.json").exists()


def test_broken_settings_and_organizer_files_never_raise(tmp_path):
    (tmp_path / "sound-engine.json").write_text("[", encoding="utf-8")
    assert _migrate(tmp_path) == []
    switch = _switch(tmp_path, False)
    (tmp_path / "organizer.json").write_text("{", encoding="utf-8")
    errors = _migrate(tmp_path)
    assert len(errors) == 1 and errors[0].startswith("organizer.json: ")
    assert _read(switch)["enabled"] is False


def test_organ_service_runs_the_migration_before_loading_the_last_profile(tmp_path):
    _profile(tmp_path, "One")
    ProfileStore(tmp_path / "profiles").set_last_used_profile(f"{sum(b'One'):032x}")
    _switch(tmp_path, False)
    service = OrganService(tmp_path / "organizer.json")
    assert service.active_profile_name == "One"
    assert service.state.engine_mode == "off"


def test_migration_errors_stay_visible_in_the_profile_errors(tmp_path, monkeypatch):
    _profile(tmp_path, "One")
    _switch(tmp_path, False)

    def fail(path):
        raise OSError("locked")

    monkeypatch.setattr(
        "organizer.services.engine_mode_migration.drop_legacy_enabled", fail)
    service = OrganService(tmp_path / "organizer.json")
    assert "sound-engine.json: locked" in service.profile_storage_errors
    service.list_profiles()  # the profile panel rebuilds the list from here
    assert "sound-engine.json: locked" in service.profile_storage_errors
