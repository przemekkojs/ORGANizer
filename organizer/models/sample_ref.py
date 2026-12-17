"""A profile voice's reference to a library voice (Qt-free)."""
from __future__ import annotations

import math
from dataclasses import dataclass

MIN_SAMPLE_VOLUME_DB = -40.0
MAX_SAMPLE_VOLUME_DB = 12.0
MAX_SAMPLE_CENTS = 100.0


def _safe_path(path: str) -> bool:
    text = path.replace("\\", "/")
    parts = text.split("/")
    return not (text.startswith("/") or ":" in text or "\0" in text
                or any(p in ("", ".", "..") or not p.rstrip(" .") for p in parts))


@dataclass(frozen=True)
class SampleVoiceRef:
    library_voice_id: str
    rel_path: str  # "<import folder>/<file>.voice"
    volume_db: float = 0.0
    cents: float = 0.0

    def __post_init__(self) -> None:
        if not isinstance(self.library_voice_id, str) or not self.library_voice_id:
            raise ValueError("library voice id is empty")
        if not isinstance(self.rel_path, str) or not self.rel_path or not _safe_path(self.rel_path):
            raise ValueError(f"bad library path: {self.rel_path!r}")
        for name, value, low, high in (
                ("volume", self.volume_db, MIN_SAMPLE_VOLUME_DB, MAX_SAMPLE_VOLUME_DB),
                ("cents", self.cents, -MAX_SAMPLE_CENTS, MAX_SAMPLE_CENTS)):
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not math.isfinite(value) or not low <= value <= high):
                raise ValueError(f"{name} out of range: {value!r}")

    def to_dict(self) -> dict:
        return {"voice_id": self.library_voice_id, "path": self.rel_path,
                "volume_db": float(self.volume_db), "cents": float(self.cents)}


def read_sample_ref(value) -> SampleVoiceRef | None:
    """A saved reference; ``None`` for a missing or invalid one (never raises)."""
    if not isinstance(value, dict):
        return None
    try:
        return SampleVoiceRef(value.get("voice_id"), value.get("path"),
                              value.get("volume_db", 0.0), value.get("cents", 0.0))
    except (ValueError, TypeError):
        return None
