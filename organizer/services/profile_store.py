import re
import uuid
from datetime import date
from pathlib import Path
from typing import Any

from organizer.services import profile_io, profile_validation
from organizer.services.profile_io import (
    is_related_filename as _is_related_filename,
    safe_stem as _safe_stem,
)
from organizer.services.profile_validation import (
    ProfileStorageError,
    required_name as _required_name,
)


class ProfileStore:
    VERSION = 20  # 20: mixture ranks and breaks; 19: split keyboard, locked instruments; 18: harmonizer settings; 17: keyboard compass and options, reverb width, Floating Division switched off, swell depth and shape; 16: keyboard registrations, pedal CC range; 15: Floating Division and accessories; 14: manual hierarchy; 13: synthesized voice; 12: voice noise role; 11: divisionals, bass/melody couplers; 10: keyboard inputs; 9: tremolo depth, sample release limit and key voicing, MIDI message types; 8: voice fit; 7: voice width and keyboard positions; 3: engine options; 4: voice sample reference; 5: keyboards and swells may have no device; 6: reverb options
    SUPPORTED_VERSIONS = (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20)
    COMBINATION_COUNT = 10_000

    def __init__(self, directory: str | Path) -> None:
        self.directory = Path(directory)
        self.last_errors: list[str] = []

    def list_profiles(self) -> list[dict[str, str]]:
        self.last_errors = []
        if not self.directory.exists():
            return []
        profiles = []
        seen_ids: set[str] = set()
        seen_names: set[str] = set()
        for path in sorted(self.directory.glob("*.json")):
            if path.name.startswith(".") or _is_related_filename(path.name):
                continue
            try:
                data = self._read_json(path)
                if not {
                    "profile_id",
                    "name",
                    "state",
                } <= data.keys():
                    raise ProfileStorageError("Invalid profile structure")
                if not {
                    "combination_file",
                    "combination_configs",
                } & data.keys():
                    raise ProfileStorageError("Invalid profile structure")
                profile_id = self._required_id(data, "profile_id")
                name = self._required_string(data, "name")
                if data.get("version") not in self.SUPPORTED_VERSIONS:
                    raise ProfileStorageError("Unsupported profile version")
                if profile_id in seen_ids or name.casefold() in seen_names:
                    raise ProfileStorageError(
                        "Duplicate profile identifier or name"
                    )
                seen_ids.add(profile_id)
                seen_names.add(name.casefold())
                profiles.append({"profile_id": profile_id, "name": name})
            except ProfileStorageError as exc:
                self.last_errors.append(f"{path.name}: {exc}")
        return profiles

    def created(self, profile_id: str) -> str | None:
        """The day the profile was first saved (ISO), if it was recorded."""
        try:
            value = self._find_profile(profile_id)[1].get("created")
        except ProfileStorageError:
            return None
        return value if isinstance(value, str) else None

    @staticmethod
    def _today() -> str:
        return date.today().isoformat()

    def read_last_used_profile(self) -> str | None:
        path = self.directory / ".last-used.json"
        if not path.exists():
            return None
        data = self._read_json(path)
        if data.get("version") not in self.SUPPORTED_VERSIONS:
            raise ProfileStorageError("Unsupported last-used profile version")
        value = data.get("profile_id")
        if value is not None and (
            not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{32}", value)
        ):
            raise ProfileStorageError("Invalid last-used profile identifier")
        return value

    def set_last_used_profile(self, profile_id: str | None) -> None:
        if profile_id is None:
            (self.directory / ".last-used.json").unlink(missing_ok=True)
            return
        self._validate_id(profile_id, "profile")
        self._write_json(
            self.directory / ".last-used.json",
            {"version": self.VERSION, "profile_id": profile_id},
        )

    def load_profile(self, profile_id: str) -> dict[str, Any]:
        path, profile = self._find_profile(profile_id)
        combination_records = profile.get("combination_configs")
        if combination_records is None:
            slots_filename = profile.get("combination_file")
            slots_path = self._related_path(
                path, slots_filename, "-COMB-Slots.json"
            )
            slots_data = self._read_json(slots_path)
            self._validate_combination_file(slots_data, profile_id)
            legacy_config_id = uuid.uuid5(
                uuid.NAMESPACE_URL,
                f"organizer-profile:{profile_id}:combinations:Default",
            ).hex
            combination_configs = [
                {
                    "config_id": legacy_config_id,
                    "name": "Default",
                    "slots": slots_data["slots"],
                }
            ]
            active_combination_id = legacy_config_id
        else:
            if not isinstance(combination_records, list) or not combination_records:
                raise ProfileStorageError(
                    "Profile must contain at least one combination set"
                )
            combination_configs = []
            seen_combination_ids: set[str] = set()
            seen_combination_names: set[str] = set()
            for record in combination_records:
                if not isinstance(record, dict):
                    raise ProfileStorageError("Invalid combination set list")
                config_id = self._required_id(record, "config_id")
                name = self._required_string(record, "name")
                if (
                    config_id in seen_combination_ids
                    or name.casefold() in seen_combination_names
                ):
                    raise ProfileStorageError(
                        "Duplicate combination set identifier or name"
                    )
                seen_combination_ids.add(config_id)
                seen_combination_names.add(name.casefold())
                config_path = self._related_path(
                    path,
                    record.get("file"),
                    f"-COMB-{_safe_stem(name)}-{config_id[:8]}.json",
                )
                config_data = self._read_json(config_path)
                if (
                    config_data.get("version") not in self.SUPPORTED_VERSIONS
                    or config_data.get("profile_id") != profile_id
                    or config_data.get("config_id") != config_id
                    or config_data.get("name") != name
                ):
                    raise ProfileStorageError(
                        f"Invalid combination set '{name}'"
                    )
                self._validate_combination_file(config_data, profile_id)
                combination_configs.append(
                    {
                        "config_id": config_id,
                        "name": name,
                        "slots": config_data["slots"],
                    }
                )
            active_combination_id = self._required_id(
                profile, "active_combination_id"
            )
            if active_combination_id not in seen_combination_ids:
                raise ProfileStorageError(
                    "Profile references a missing active combination set"
                )

        active_combination = next(
            item
            for item in combination_configs
            if item["config_id"] == active_combination_id
        )

        config_records = profile.get("crescendo_configs")
        if not isinstance(config_records, list) or not config_records:
            raise ProfileStorageError(
                "Profile must contain at least one Crescendo configuration"
            )
        configs: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        seen_names: set[str] = set()
        for record in config_records:
            if not isinstance(record, dict):
                raise ProfileStorageError("Invalid Crescendo configuration list")
            config_id = self._required_id(record, "config_id")
            name = self._required_string(record, "name")
            if config_id in seen_ids or name.casefold() in seen_names:
                raise ProfileStorageError(
                    "Duplicate Crescendo configuration identifier or name"
                )
            seen_ids.add(config_id)
            seen_names.add(name.casefold())
            config_path = self._related_path(
                path,
                record.get("file"),
                f"-CR-{_safe_stem(name)}-{config_id[:8]}.json",
            )
            config_data = self._read_json(config_path)
            if (
                config_data.get("version") not in self.SUPPORTED_VERSIONS
                or config_data.get("profile_id") != profile_id
                or config_data.get("config_id") != config_id
                or config_data.get("name") != name
                or not isinstance(config_data.get("stages"), list)
            ):
                raise ProfileStorageError(
                    f"Invalid Crescendo configuration '{name}'"
                )
            configs.append(
                {"config_id": config_id, "name": name, "stages": config_data["stages"]}
            )

        active_id = self._required_id(profile, "active_crescendo_id")
        if active_id not in seen_ids:
            raise ProfileStorageError(
                "Profile references a missing active Crescendo configuration"
            )
        state = profile.get("state")
        if not isinstance(state, dict):
            raise ProfileStorageError("Profile state must be a JSON object")
        midi_devices = profile.get("midi_devices", [])
        if not isinstance(midi_devices, list):
            raise ProfileStorageError("MIDI device assignments must be a list")
        return {
            "profile_id": profile_id,
            "name": self._required_string(profile, "name"),
            "state": state,
            "slots": active_combination["slots"],
            "combination_configs": combination_configs,
            "active_combination_id": active_combination_id,
            "crescendo_configs": configs,
            "active_crescendo_id": active_id,
            "midi_devices": midi_devices,
        }

    def save_combination_slots(
        self, profile_id: str, slots: list[dict[str, Any]]
    ) -> None:
        stored = self.load_profile(profile_id)
        configs = [
            {
                **item,
                "slots": (
                    slots
                    if item["config_id"] == stored["active_combination_id"]
                    else item["slots"]
                ),
            }
            for item in stored["combination_configs"]
        ]
        self.save_profile(
            profile_id,
            stored["name"],
            stored["state"],
            configs,
            stored["active_combination_id"],
            stored["crescendo_configs"],
            stored["active_crescendo_id"],
            stored["midi_devices"],
        )

    def save_crescendo_configs(
        self,
        profile_id: str,
        configs: list[dict[str, Any]],
        active_crescendo_id: str,
    ) -> None:
        stored = self.load_profile(profile_id)
        self.save_profile(
            profile_id,
            stored["name"],
            stored["state"],
            stored["combination_configs"],
            stored["active_combination_id"],
            configs,
            active_crescendo_id,
            stored["midi_devices"],
        )

    def save_combination_configs(
        self,
        profile_id: str,
        configs: list[dict[str, Any]],
        active_combination_id: str,
    ) -> None:
        stored = self.load_profile(profile_id)
        self.save_profile(
            profile_id,
            stored["name"],
            stored["state"],
            configs,
            active_combination_id,
            stored["crescendo_configs"],
            stored["active_crescendo_id"],
            stored["midi_devices"],
        )

    def save_profile(
        self,
        profile_id: str,
        name: str,
        state: dict[str, Any],
        combination_configs: list[dict[str, Any]],
        active_combination_id: str,
        crescendo_configs: list[dict[str, Any]],
        active_crescendo_id: str,
        midi_devices: list[dict[str, Any]],
    ) -> None:
        self._validate_id(profile_id, "profile")
        name = _required_name(name, "profile")
        if not combination_configs:
            raise ProfileStorageError("A profile must contain a combination set")
        if not crescendo_configs:
            raise ProfileStorageError(
                "A profile must contain at least one Crescendo configuration"
            )

        old_path: Path | None = None
        old_profile: dict[str, Any] | None = None
        try:
            old_path, old_profile = self._find_profile(profile_id)
        except ProfileStorageError as exc:
            if "was not found" not in str(exc):
                raise

        target_path = self._profile_path(name)
        if target_path.exists() and (
            old_path is None or target_path.name.casefold() != old_path.name.casefold()
        ):
            raise ProfileStorageError(
                f"A profile file already exists for '{name}'"
            )
        self._ensure_unique_profile_name(name, profile_id)

        config_ids: set[str] = set()
        config_names: set[str] = set()
        config_filenames: set[str] = set()
        config_metadata = []
        config_writes: list[tuple[Path, dict[str, Any]]] = []
        for config in crescendo_configs:
            config_id = config.get("config_id")
            if not isinstance(config_id, str):
                raise ProfileStorageError("Invalid Crescendo configuration identifier")
            self._validate_id(config_id, "Crescendo configuration")
            config_name = _required_name(config.get("name"), "Crescendo")
            if (
                config_id in config_ids
                or config_name.casefold() in config_names
            ):
                raise ProfileStorageError(
                    "Crescendo configuration names must be unique within a profile"
                )
            if not isinstance(config.get("stages"), list):
                raise ProfileStorageError("Invalid Crescendo stages")
            config_ids.add(config_id)
            config_names.add(config_name.casefold())
            config_path = self._crescendo_path(name, config_name, config_id)
            if config_path.name.casefold() in config_filenames:
                raise ProfileStorageError(
                    "Crescendo configuration filename collision"
                )
            config_filenames.add(config_path.name.casefold())
            config_metadata.append(
                {
                    "config_id": config_id,
                    "name": config_name,
                    "file": config_path.name,
                }
            )
            config_writes.append(
                (
                    config_path,
                    {
                        "version": self.VERSION,
                        "profile_id": profile_id,
                        "config_id": config_id,
                        "name": config_name,
                        "stages": config["stages"],
                    },
                )
            )
        if active_crescendo_id not in config_ids:
            raise ProfileStorageError(
                "Active Crescendo configuration does not belong to this profile"
            )

        combination_ids: set[str] = set()
        combination_names: set[str] = set()
        combination_filenames: set[str] = set()
        combination_metadata = []
        combination_writes: list[tuple[Path, dict[str, Any]]] = []
        for config in combination_configs:
            config_id = config.get("config_id")
            if not isinstance(config_id, str):
                raise ProfileStorageError("Invalid combination set identifier")
            self._validate_id(config_id, "combination set")
            config_name = _required_name(config.get("name"), "combination set")
            if (
                config_id in combination_ids
                or config_name.casefold() in combination_names
            ):
                raise ProfileStorageError(
                    "Combination set names must be unique within a profile"
                )
            slots = config.get("slots")
            self._validate_slots(slots)
            combination_ids.add(config_id)
            combination_names.add(config_name.casefold())
            config_path = self._combination_path(name, config_name, config_id)
            if config_path.name.casefold() in combination_filenames:
                raise ProfileStorageError("Combination set filename collision")
            combination_filenames.add(config_path.name.casefold())
            combination_metadata.append(
                {
                    "config_id": config_id,
                    "name": config_name,
                    "file": config_path.name,
                }
            )
            combination_writes.append(
                (
                    config_path,
                    {
                        "version": self.VERSION,
                        "profile_id": profile_id,
                        "config_id": config_id,
                        "name": config_name,
                        "slots": slots,
                    },
                )
            )
        if active_combination_id not in combination_ids:
            raise ProfileStorageError(
                "Active combination set does not belong to this profile"
            )

        state_data = dict(state)
        state_data.pop("combination_presets", None)
        state_data.pop("combination_configs", None)
        state_data.pop("crescendo_stages", None)
        if not isinstance(midi_devices, list):
            raise ProfileStorageError("MIDI device assignments must be a list")
        profile_data = {
            "version": self.VERSION,
            "profile_id": profile_id,
            "name": name,
            "state": state_data,
            "combination_configs": combination_metadata,
            "active_combination_id": active_combination_id,
            "crescendo_configs": config_metadata,
            "active_crescendo_id": active_crescendo_id,
            "midi_devices": midi_devices,
        }
        # Set once; profiles saved before it was kept stay without.
        created = (self._today() if old_profile is None
                   else old_profile.get("created"))
        if created is not None:
            profile_data["created"] = created
        target_paths = {
            target_path,
            *(item[0] for item in combination_writes),
            *(item[0] for item in config_writes),
        }
        allowed_paths = set()
        if old_profile is not None and old_path is not None:
            allowed_paths = {
                str(path).casefold()
                for path in (
                    old_path,
                    *self._referenced_paths(old_path, old_profile),
                )
            }
        for target in target_paths:
            if (
                target.exists()
                and str(target).casefold() not in allowed_paths
            ):
                raise ProfileStorageError(
                    f"Storage filename collision: {target.name}"
                )

        try:
            for combination_path, combination_data in combination_writes:
                self._write_json(combination_path, combination_data)
            for config_path, config_data in config_writes:
                self._write_json(config_path, config_data)
            self._write_json(target_path, profile_data)
        except ProfileStorageError as exc:
            cleanup_errors = []
            for target in target_paths:
                if str(target).casefold() in allowed_paths:
                    continue
                try:
                    target.unlink(missing_ok=True)
                except OSError as cleanup_exc:
                    cleanup_errors.append(f"{target.name}: {cleanup_exc}")
            if cleanup_errors:
                raise ProfileStorageError(
                    f"{exc}; temporary profile files could not be removed: "
                    + "; ".join(cleanup_errors)
                ) from exc
            raise

        if old_profile is not None and old_path is not None:
            old_related = self._referenced_paths(old_path, old_profile)
            new_related = {
                str(path).casefold()
                for path in (
                    *(item[0] for item in combination_writes),
                    *(item[0] for item in config_writes),
                )
            }
            for old_related_path in old_related:
                if str(old_related_path).casefold() not in new_related:
                    old_related_path.unlink(missing_ok=True)
            if (
                old_path.name.casefold() != target_path.name.casefold()
                and old_path.exists()
            ):
                old_path.unlink()

    def delete_profile(self, profile_id: str) -> None:
        path, profile = self._find_profile(profile_id)
        related = self._referenced_paths(path, profile)
        last_used_profile_id = self.read_last_used_profile()
        for related_path in related:
            related_path.unlink(missing_ok=True)
        path.unlink()
        if last_used_profile_id == profile_id:
            self.set_last_used_profile(None)
    def _find_profile(self, profile_id: str) -> tuple[Path, dict[str, Any]]:
        return profile_io.find_profile(self, profile_id)

    def _ensure_unique_profile_name(self, name: str, profile_id: str) -> None:
        return profile_io.ensure_unique_profile_name(self, name, profile_id)

    def _profile_path(self, name: str) -> Path:
        return profile_io.profile_path(self, name)

    def _combination_path(
        self, profile_name: str, name: str, config_id: str
    ) -> Path:
        return profile_io.combination_path(self, profile_name, name, config_id)

    def _crescendo_path(self, profile_name: str, name: str, config_id: str) -> Path:
        return profile_io.crescendo_path(self, profile_name, name, config_id)

    def _related_path(
        self, profile_path: Path, filename: Any, suffix: str
    ) -> Path:
        return profile_io.related_path(self, profile_path, filename, suffix)

    def _referenced_paths(
        self, profile_path: Path, profile: dict[str, Any]
    ) -> set[Path]:
        return profile_io.referenced_paths(self, profile_path, profile)

    def _validate_combination_file(
        self, data: dict[str, Any], profile_id: str
    ) -> None:
        return profile_validation.validate_combination_file(self, data, profile_id)

    def _validate_slots(self, slots: Any) -> None:
        return profile_validation.validate_slots(self, slots)

    def _read_json(self, path: Path) -> dict[str, Any]:
        return profile_io.read_json(self, path)

    def _write_json(self, path: Path, value: dict[str, Any]) -> None:
        return profile_io.write_json(self, path, value)

    _required_id = staticmethod(profile_validation.required_id)
    _required_string = staticmethod(profile_validation.required_string)
    _validate_id = staticmethod(profile_validation.validate_id)
