"""Persisted sound engine settings (Qt-free, JSON)."""
from __future__ import annotations

import json
import math
import os
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

SAMPLE_RATES = (44100, 48000, 96000)
DRIVER_SHARED = "shared"
DRIVER_WASAPI_EXCLUSIVE = "wasapi-exclusive"
DRIVERS: tuple[str, ...] = (DRIVER_SHARED, DRIVER_WASAPI_EXCLUSIVE)
MIN_POLYPHONY = 8
MAX_POLYPHONY = 16384
SAMPLE_BITS = (16, 24)


@dataclass
class SoundSettings:
    device: str | None = None
    buffer_size: int = 512
    sample_rate: int = 48000
    max_polyphony: int = 2048
    master_volume: float = 0.8
    driver: str = DRIVER_SHARED
    sample_bits: int = 16  # sampler memory format (not used yet)


def default_settings_path() -> Path:
    return Path.home() / ".organizer" / "sound-engine.json"


def _is_num(v) -> bool:
    # Fractional values are truncated intentionally; non-finite ones and ints
    # beyond float range (isfinite raises OverflowError) are ignored.
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        return False
    try:
        return math.isfinite(v)
    except OverflowError:
        return False


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _read_object(path: Path) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def read_legacy_enabled(path: Path) -> bool | None:
    """The stored global engine switch, or None if the file has none."""
    value = _read_object(path).get("enabled")
    return value if isinstance(value, bool) else None


def drop_legacy_enabled(path: Path) -> None:
    data = _read_object(path)
    if "enabled" in data:
        del data["enabled"]
        _write_json(Path(path), data)


class SoundSettingsStore:
    def __init__(self, path: Path):
        self.path = Path(path)

    def load(self) -> SoundSettings:
        s = SoundSettings()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return s
        if not isinstance(data, dict):
            return s
        if isinstance(data.get("device"), str):
            s.device = data["device"]
        if _is_num(data.get("buffer_size")):
            s.buffer_size = max(64, min(4096, int(data["buffer_size"])))
        if _is_num(data.get("sample_rate")):
            rate = int(data["sample_rate"])
            if rate in SAMPLE_RATES:
                s.sample_rate = rate
        if _is_num(data.get("max_polyphony")):
            s.max_polyphony = max(MIN_POLYPHONY, min(MAX_POLYPHONY, int(data["max_polyphony"])))
        if _is_num(data.get("master_volume")):
            s.master_volume = max(0.0, min(1.0, float(data["master_volume"])))
        if data.get("driver") in DRIVERS:
            s.driver = data["driver"]
        if _is_num(data.get("sample_bits")) and data["sample_bits"] in SAMPLE_BITS:
            s.sample_bits = int(data["sample_bits"])
        return s

    def save(self, settings: SoundSettings) -> None:
        data = asdict(settings)
        # A legacy "enabled" marks a pending migration: keep it until
        # drop_legacy_enabled removes it.
        stored = _read_object(self.path)
        if "enabled" in stored:
            data["enabled"] = stored["enabled"]
        _write_json(self.path, data)
