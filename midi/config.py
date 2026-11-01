import json
import os
import tempfile
from pathlib import Path
from typing import Any

from midi.exceptions import ConfigurationError


class ConfigStore:
    def __init__(self, path: str | os.PathLike[str] | None) -> None:
        self.path = Path(path) if path is not None else None

    def load(self) -> dict[str, Any]:
        if self.path is None or not self.path.exists():
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise ConfigurationError(f"Could not load MIDI configuration: {exc}") from exc
        if not isinstance(data, dict):
            raise ConfigurationError("MIDI configuration must be a JSON object")
        if data and data.get("version") != 1:
            raise ConfigurationError("Unsupported MIDI configuration version")
        devices = data.get("devices", {})
        routes = data.get("routes", [])
        if not isinstance(devices, dict) or not isinstance(routes, list):
            raise ConfigurationError("MIDI configuration has an invalid structure")
        return data

    def save(self, data: dict[str, Any]) -> None:
        if self.path is None:
            return
        temporary_path: Path | None = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self.path.parent,
                prefix=f".{self.path.name}.",
                suffix=".tmp",
                delete=False,
            ) as temporary_file:
                temporary_path = Path(temporary_file.name)
                json.dump(data, temporary_file, indent=2, sort_keys=True)
                temporary_file.write("\n")
                temporary_file.flush()
                os.fsync(temporary_file.fileno())
            os.replace(temporary_path, self.path)
        except (OSError, TypeError, ValueError) as exc:
            if temporary_path is not None:
                try:
                    temporary_path.unlink(missing_ok=True)
                except OSError:
                    pass
            raise ConfigurationError(f"Could not save MIDI configuration: {exc}") from exc
