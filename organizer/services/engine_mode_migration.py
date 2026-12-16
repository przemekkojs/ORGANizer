"""One-time move of the global "sound engine on" switch into the profiles.

The legacy ``"enabled"`` key of ``sound-engine.json`` marks the migration as
pending: it is dropped only after everything was written without error.
"""
from pathlib import Path

from midi.config import ConfigStore
from organizer.services import profile_io
from organizer.services.profile_store import ProfileStore
from sound.settings import drop_legacy_enabled, read_legacy_enabled

_VERSION_WITH_ENGINE_OPTIONS = 3


def migrate_legacy_engine_switch(
    profile_directory: Path,
    config_path: Path | None,
    sound_settings_path: Path,
) -> list[str]:
    """Returns the errors; never raises and never overwrites a stored mode."""
    enabled = read_legacy_enabled(sound_settings_path)
    if enabled is None:
        return []
    errors: list[str] = []
    if not enabled:
        store = ProfileStore(profile_directory)
        try:
            paths = sorted(Path(profile_directory).glob("*.json"))
        except OSError as exc:
            paths = []
            errors.append(f"{Path(profile_directory).name}: {exc}")
        for path in paths:
            if path.name.startswith(".") or profile_io.is_related_filename(path.name):
                continue
            try:
                _switch_off_profile(store, path)
            except Exception as exc:  # start-up must go on
                errors.append(f"{path.name}: {exc}")
        if config_path is not None:
            try:
                _switch_off_config(config_path)
            except Exception as exc:
                errors.append(f"{Path(config_path).name}: {exc}")
    if not errors:
        try:
            drop_legacy_enabled(sound_settings_path)
        except Exception as exc:
            errors.append(f"{Path(sound_settings_path).name}: {exc}")
    return errors


def _switch_off_profile(store: ProfileStore, path: Path) -> None:
    data = profile_io.read_json(store, path)
    state = data.get("state")
    # Version 3+ was saved by this build (which omits the default mode), so its
    # mode is already chosen.
    if not (
        {"profile_id", "name"} <= data.keys()
        and isinstance(state, dict)
        and data.get("version") in store.SUPPORTED_VERSIONS
        and data["version"] < _VERSION_WITH_ENGINE_OPTIONS
        and "engine_mode" not in state
    ):
        return
    state["engine_mode"] = "off"
    data["version"] = _VERSION_WITH_ENGINE_OPTIONS
    profile_io.write_json(store, path, data)


def _switch_off_config(config_path: Path) -> None:
    config = ConfigStore(config_path)
    data = config.load()
    organizer = data.setdefault("organizer", {})
    if not isinstance(organizer, dict):
        raise ValueError("Organizer configuration must be a JSON object")
    if "engine_mode" in organizer:
        return
    organizer["engine_mode"] = "off"
    data.setdefault("version", 1)
    for key, default in (("devices", {}), ("routes", []), ("midi_devices", [])):
        data.setdefault(key, default)
    config.save(data)
