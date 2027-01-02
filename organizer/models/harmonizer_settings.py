"""The profile's harmonizer settings (keyboard ids and the key)."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

MODES = ("major", "minor")


@dataclass(frozen=True)
class HarmonizerSettings:
    solo: str = ""      # the melody is read from this keyboard
    chords: str = ""    # the inner voices go here
    bass: str = ""      # and the bass here
    tonic: int = 0      # 0 = C .. 11 = B
    mode: str = "major"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def read_harmonizer(data: Any) -> HarmonizerSettings:
    """Anything unusable reads as its default."""
    if not isinstance(data, dict):
        return HarmonizerSettings()
    values: dict[str, Any] = {
        name: data[name] for name in ("solo", "chords", "bass")
        if isinstance(data.get(name), str)}
    tonic = data.get("tonic")
    if isinstance(tonic, int) and not isinstance(tonic, bool) and 0 <= tonic <= 11:
        values["tonic"] = tonic
    if data.get("mode") in MODES:
        values["mode"] = data["mode"]
    return HarmonizerSettings(**values)
