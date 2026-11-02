import json
import os
import re
import tempfile
import uuid
from pathlib import Path
from typing import Any


class ProfileStorageError(ValueError):
    pass


class ProfileStore:
    VERSION = 1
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
                if data.get("version") != self.VERSION:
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

    def read_last_used_profile(self) -> str | None:
        path = self.directory / ".last-used.json"
        if not path.exists():
            return None
        data = self._read_json(path)
        if data.get("version") != self.VERSION:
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
                    config_data.get("version") != self.VERSION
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
                config_data.get("version") != self.VERSION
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
        self._validate_id(profile_id, "profile")
        errors: list[str] = []
        if self.directory.exists():
            for path in self.directory.glob("*.json"):
                if path.name.startswith(".") or _is_related_filename(path.name):
                    continue
                try:
                    data = self._read_json(path)
                except ProfileStorageError as exc:
                    errors.append(f"{path.name}: {exc}")
                    continue
                if data.get("profile_id") == profile_id:
                    if "state" not in data or not {
                        "combination_file",
                        "combination_configs",
                    } & data.keys():
                        raise ProfileStorageError("Invalid profile structure")
                    if data.get("version") != self.VERSION:
                        raise ProfileStorageError("Unsupported profile version")
                    return path, data
        if errors:
            raise ProfileStorageError(
                "Could not safely read profile files: " + "; ".join(errors)
            )
        raise ProfileStorageError("Profile was not found")

    def _ensure_unique_profile_name(self, name: str, profile_id: str) -> None:
        for profile in self.list_profiles():
            if (
                profile["profile_id"] != profile_id
                and profile["name"].casefold() == name.casefold()
            ):
                raise ProfileStorageError(
                    f"A profile named '{name}' already exists"
                )
        if self.last_errors:
            raise ProfileStorageError(
                "Could not safely check profile names: "
                + "; ".join(self.last_errors)
            )

    def _profile_path(self, name: str) -> Path:
        stem = _safe_stem(name)
        if _is_related_filename(f"{stem}.json"):
            raise ProfileStorageError(
                "The profile name conflicts with a reserved storage filename"
            )
        return self.directory / f"{stem}.json"

    def _combination_path(
        self, profile_name: str, name: str, config_id: str
    ) -> Path:
        return self.directory / (
            f"{_safe_stem(profile_name)}-COMB-{_safe_stem(name)}-"
            f"{config_id[:8]}.json"
        )

    def _crescendo_path(self, profile_name: str, name: str, config_id: str) -> Path:
        return self.directory / (
            f"{_safe_stem(profile_name)}-CR-{_safe_stem(name)}-{config_id[:8]}.json"
        )

    def _related_path(
        self, profile_path: Path, filename: Any, suffix: str
    ) -> Path:
        if (
            not isinstance(filename, str)
            or Path(filename).name != filename
            or filename != f"{profile_path.stem}{suffix}"
        ):
            raise ProfileStorageError("Invalid profile data filename")
        return self.directory / filename

    def _referenced_paths(
        self, profile_path: Path, profile: dict[str, Any]
    ) -> set[Path]:
        paths: set[Path] = set()
        combination_records = profile.get("combination_configs")
        if combination_records is None:
            paths.add(
                self._related_path(
                    profile_path,
                    profile.get("combination_file"),
                    "-COMB-Slots.json",
                )
            )
        elif isinstance(combination_records, list):
            for record in combination_records:
                if not isinstance(record, dict):
                    raise ProfileStorageError("Invalid combination set list")
                config_id = self._required_id(record, "config_id")
                name = self._required_string(record, "name")
                expected = self._combination_path(
                    profile_path.stem, name, config_id
                ).name
                if record.get("file") != expected:
                    raise ProfileStorageError("Invalid combination set filename")
                paths.add(self.directory / expected)
        else:
            raise ProfileStorageError("Invalid combination set list")
        config_records = profile.get("crescendo_configs")
        if not isinstance(config_records, list):
            raise ProfileStorageError("Invalid Crescendo configuration list")
        for record in config_records:
            if not isinstance(record, dict):
                raise ProfileStorageError("Invalid Crescendo configuration list")
            config_id = self._required_id(record, "config_id")
            name = self._required_string(record, "name")
            expected = self._crescendo_path(
                profile_path.stem, name, config_id
            ).name
            if record.get("file") != expected:
                raise ProfileStorageError("Invalid Crescendo data filename")
            paths.add(self.directory / expected)
        return paths

    def _validate_combination_file(
        self, data: dict[str, Any], profile_id: str
    ) -> None:
        if data.get("version") != self.VERSION or data.get("profile_id") != profile_id:
            raise ProfileStorageError(
                "Combination data belongs to another profile or version"
            )
        self._validate_slots(data.get("slots"))

    def _validate_slots(self, slots: Any) -> None:
        if (
            not isinstance(slots, list)
            or len(slots) != self.COMBINATION_COUNT
        ):
            raise ProfileStorageError(
                f"Combination data must contain exactly "
                f"{self.COMBINATION_COUNT} slots"
            )
        for number, slot in enumerate(slots):
            if (
                not isinstance(slot, dict)
                or type(slot.get("number")) is not int
                or slot["number"] != number
                or not isinstance(slot.get("voice_states"), list)
                or not isinstance(slot.get("coupler_states"), list)
            ):
                raise ProfileStorageError(
                    f"Invalid combination slot at index {number}"
                )
            for voice in slot["voice_states"]:
                if (
                    not isinstance(voice, dict)
                    or type(voice.get("voice_id")) is not int
                    or not 0 <= voice["voice_id"] <= 255
                    or not isinstance(voice.get("state"), bool)
                ):
                    raise ProfileStorageError(
                        f"Invalid voice state in combination slot {number}"
                    )
            for coupler in slot["coupler_states"]:
                if (
                    not isinstance(coupler, dict)
                    or not isinstance(coupler.get("source_id"), str)
                    or not isinstance(coupler.get("destination_id"), str)
                    or type(coupler.get("octave_shift")) is not int
                    or not -127 <= coupler["octave_shift"] <= 127
                    or not isinstance(coupler.get("state"), bool)
                ):
                    raise ProfileStorageError(
                        f"Invalid coupler state in combination slot {number}"
                    )

    def _read_json(self, path: Path) -> dict[str, Any]:
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise ProfileStorageError(f"File not found: {path.name}") from exc
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise ProfileStorageError(f"Could not read {path.name}: {exc}") from exc
        if not isinstance(value, dict):
            raise ProfileStorageError(f"{path.name} must contain a JSON object")
        return value

    def _write_json(self, path: Path, value: dict[str, Any]) -> None:
        temporary_path: Path | None = None
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self.directory,
                prefix=f".{path.name}.",
                suffix=".tmp",
                delete=False,
            ) as file:
                temporary_path = Path(file.name)
                json.dump(value, file, ensure_ascii=False, indent=2)
                file.write("\n")
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary_path, path)
        except (OSError, TypeError, ValueError) as exc:
            if temporary_path is not None:
                try:
                    temporary_path.unlink(missing_ok=True)
                except OSError:
                    pass
            raise ProfileStorageError(f"Could not save {path.name}: {exc}") from exc

    @staticmethod
    def _required_id(data: dict[str, Any], key: str) -> str:
        value = data.get(key)
        if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{32}", value):
            raise ProfileStorageError(f"Invalid {key}")
        return value

    @staticmethod
    def _required_string(data: dict[str, Any], key: str) -> str:
        value = data.get(key)
        if not isinstance(value, str) or not value.strip():
            raise ProfileStorageError(f"Invalid {key}")
        return value

    @staticmethod
    def _validate_id(value: str, kind: str) -> None:
        if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{32}", value):
            raise ProfileStorageError(f"Invalid {kind} identifier")


def _safe_stem(value: str) -> str:
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", value.strip())
    stem = stem.strip(" .").lstrip(".")[:80].rstrip(" .")
    if not stem:
        stem = "Profile"
    if stem.split(".", 1)[0].upper() in {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{index}" for index in range(1, 10)),
        *(f"LPT{index}" for index in range(1, 10)),
    }:
        stem = f"_{stem}"
    return stem


def _is_related_filename(name: str) -> bool:
    stem = Path(name).stem
    return stem.endswith("-COMB-Slots") or bool(
        re.search(r"-(?:COMB|CR)-.+-[0-9a-f]{8}$", stem)
    )


def _required_name(value: Any, kind: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ProfileStorageError(f"A {kind} name is required")
    return value.strip()
