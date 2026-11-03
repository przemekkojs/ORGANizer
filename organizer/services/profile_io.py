"""File paths, lookup and JSON reading/writing for ProfileStore (no Qt)."""

import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from organizer.services.profile_validation import ProfileStorageError


def find_profile(store: Any, profile_id: str) -> tuple[Path, dict[str, Any]]:
    store._validate_id(profile_id, "profile")
    errors: list[str] = []
    if store.directory.exists():
        for path in store.directory.glob("*.json"):
            if path.name.startswith(".") or is_related_filename(path.name):
                continue
            try:
                data = store._read_json(path)
            except ProfileStorageError as exc:
                errors.append(f"{path.name}: {exc}")
                continue
            if data.get("profile_id") == profile_id:
                if "state" not in data or not {
                    "combination_file",
                    "combination_configs",
                } & data.keys():
                    raise ProfileStorageError("Invalid profile structure")
                if data.get("version") not in store.SUPPORTED_VERSIONS:
                    raise ProfileStorageError("Unsupported profile version")
                return path, data
    if errors:
        raise ProfileStorageError(
            "Could not safely read profile files: " + "; ".join(errors)
        )
    raise ProfileStorageError("Profile was not found")


def ensure_unique_profile_name(store: Any, name: str, profile_id: str) -> None:
    for profile in store.list_profiles():
        if (
            profile["profile_id"] != profile_id
            and profile["name"].casefold() == name.casefold()
        ):
            raise ProfileStorageError(
                f"A profile named '{name}' already exists"
            )
    if store.last_errors:
        raise ProfileStorageError(
            "Could not safely check profile names: "
            + "; ".join(store.last_errors)
        )


def profile_path(store: Any, name: str) -> Path:
    stem = safe_stem(name)
    if is_related_filename(f"{stem}.json"):
        raise ProfileStorageError(
            "The profile name conflicts with a reserved storage filename"
        )
    return store.directory / f"{stem}.json"


def combination_path(
    store: Any, profile_name: str, name: str, config_id: str
) -> Path:
    return store.directory / (
        f"{safe_stem(profile_name)}-COMB-{safe_stem(name)}-"
        f"{config_id[:8]}.json"
    )


def crescendo_path(store: Any, profile_name: str, name: str, config_id: str) -> Path:
    return store.directory / (
        f"{safe_stem(profile_name)}-CR-{safe_stem(name)}-{config_id[:8]}.json"
    )


def related_path(
    store: Any, profile_path: Path, filename: Any, suffix: str
) -> Path:
    if (
        not isinstance(filename, str)
        or Path(filename).name != filename
        or filename != f"{profile_path.stem}{suffix}"
    ):
        raise ProfileStorageError("Invalid profile data filename")
    return store.directory / filename


def referenced_paths(
    store: Any, profile_path: Path, profile: dict[str, Any]
) -> set[Path]:
    paths: set[Path] = set()
    combination_records = profile.get("combination_configs")
    if combination_records is None:
        paths.add(
            store._related_path(
                profile_path,
                profile.get("combination_file"),
                "-COMB-Slots.json",
            )
        )
    elif isinstance(combination_records, list):
        for record in combination_records:
            if not isinstance(record, dict):
                raise ProfileStorageError("Invalid combination set list")
            config_id = store._required_id(record, "config_id")
            name = store._required_string(record, "name")
            expected = store._combination_path(
                profile_path.stem, name, config_id
            ).name
            if record.get("file") != expected:
                raise ProfileStorageError("Invalid combination set filename")
            paths.add(store.directory / expected)
    else:
        raise ProfileStorageError("Invalid combination set list")
    config_records = profile.get("crescendo_configs")
    if not isinstance(config_records, list):
        raise ProfileStorageError("Invalid Crescendo configuration list")
    for record in config_records:
        if not isinstance(record, dict):
            raise ProfileStorageError("Invalid Crescendo configuration list")
        config_id = store._required_id(record, "config_id")
        name = store._required_string(record, "name")
        expected = store._crescendo_path(
            profile_path.stem, name, config_id
        ).name
        if record.get("file") != expected:
            raise ProfileStorageError("Invalid Crescendo data filename")
        paths.add(store.directory / expected)
    return paths


def read_json(store: Any, path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ProfileStorageError(f"File not found: {path.name}") from exc
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ProfileStorageError(f"Could not read {path.name}: {exc}") from exc
    if not isinstance(value, dict):
        raise ProfileStorageError(f"{path.name} must contain a JSON object")
    return value


def write_json(store: Any, path: Path, value: dict[str, Any]) -> None:
    temporary_path: Path | None = None
    try:
        store.directory.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=store.directory,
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


def safe_stem(value: str) -> str:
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


def is_related_filename(name: str) -> bool:
    stem = Path(name).stem
    return stem.endswith("-COMB-Slots") or bool(
        re.search(r"-(?:COMB|CR)-.+-[0-9a-f]{8}$", stem)
    )
