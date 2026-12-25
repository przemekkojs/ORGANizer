"""A profile voice's reference to a library voice (Qt-free)."""
from __future__ import annotations

from dataclasses import dataclass

MIN_SAMPLE_VOLUME_DB = -40.0
MAX_SAMPLE_VOLUME_DB = 12.0
MAX_SAMPLE_CENTS = 100.0
# What a noise voice reacts to: the engine running, a register change, a key.
NOISE_ROLES = ("blower", "stop", "key")
NOISE_ROLE_LABELS = {"blower": "Blower", "stop": "Stop noise", "key": "Key noise"}


def read_noise_role(value) -> str | None:
    return value if value in NOISE_ROLES else None


MIN_RELEASE_MS = 50
MAX_RELEASE_MS = 3000
MIN_KEY_VOLUME_DB = -20.0
MAX_KEY_VOLUME_DB = 10.0
MAX_KEY_CENTS = 50.0


def _safe_path(path: str) -> bool:
    text = path.replace("\\", "/")
    parts = text.split("/")
    return not (text.startswith("/") or ":" in text or "\0" in text
                or any(p in ("", ".", "..") or not p.rstrip(" .") for p in parts))


def _in_range(value, low: float, high: float) -> bool:
    """A number (not a bool) within the limits; NaN and infinities fail."""
    return (not isinstance(value, bool) and isinstance(value, (int, float))
            and low <= value <= high)


def _release_ok(value) -> bool:
    return value is None or (isinstance(value, int)
                             and _in_range(value, MIN_RELEASE_MS, MAX_RELEASE_MS))


def _key_voicing(entry) -> tuple[int, float, float]:
    """A checked (note, dB, cents) entry."""
    note, volume_db, cents = entry
    if not (isinstance(note, int) and _in_range(note, 0, 127)
            and _in_range(volume_db, MIN_KEY_VOLUME_DB, MAX_KEY_VOLUME_DB)
            and _in_range(cents, -MAX_KEY_CENTS, MAX_KEY_CENTS)):
        raise ValueError(f"key voicing out of range: {entry!r}")
    return note, float(volume_db), float(cents)


@dataclass(frozen=True)
class SampleVoiceRef:
    library_voice_id: str
    rel_path: str  # "<import folder>/<file>.voice"
    volume_db: float = 0.0
    cents: float = 0.0
    release_ms: int | None = None  # None: the whole recorded release
    notes: tuple[tuple[int, float, float], ...] = ()  # (note, dB, cents) on top, sorted

    def __post_init__(self) -> None:
        if not isinstance(self.library_voice_id, str) or not self.library_voice_id:
            raise ValueError("library voice id is empty")
        if not isinstance(self.rel_path, str) or not self.rel_path or not _safe_path(self.rel_path):
            raise ValueError(f"bad library path: {self.rel_path!r}")
        for name, value, low, high in (
                ("volume", self.volume_db, MIN_SAMPLE_VOLUME_DB, MAX_SAMPLE_VOLUME_DB),
                ("cents", self.cents, -MAX_SAMPLE_CENTS, MAX_SAMPLE_CENTS)):
            if not _in_range(value, low, high):
                raise ValueError(f"{name} out of range: {value!r}")
        if not _release_ok(self.release_ms):
            raise ValueError(f"release out of range: {self.release_ms!r}")
        notes = tuple(sorted(_key_voicing(entry) for entry in self.notes))
        if len({note for note, _, _ in notes}) != len(notes):
            raise ValueError("a note is voiced twice")
        object.__setattr__(self, "notes", notes)

    def to_dict(self) -> dict:
        data = {"voice_id": self.library_voice_id, "path": self.rel_path,
                "volume_db": float(self.volume_db), "cents": float(self.cents)}
        if self.release_ms is not None:
            data["release_ms"] = self.release_ms
        if self.notes:
            data["notes"] = {str(note): [db, cents] for note, db, cents in self.notes}
        return data


def _read_notes(value) -> list[tuple[int, float, float]]:
    """The valid entries of a saved ``"notes"`` object; broken ones are dropped."""
    if not isinstance(value, dict):
        return []
    notes = []
    for key, offsets in value.items():
        try:
            note = int(key)
            if str(note) != key or not isinstance(offsets, list):
                continue
            volume_db, cents = offsets
            notes.append(_key_voicing((note, volume_db, cents)))
        except (ValueError, TypeError):
            continue
    return notes


def read_sample_ref(value) -> SampleVoiceRef | None:
    """A saved reference; ``None`` for a missing or invalid one (never raises)."""
    if not isinstance(value, dict):
        return None
    release_ms = value.get("release_ms")
    try:
        return SampleVoiceRef(value.get("voice_id"), value.get("path"),
                              value.get("volume_db", 0.0), value.get("cents", 0.0),
                              release_ms if _release_ok(release_ms) else None,
                              tuple(_read_notes(value.get("notes"))))
    except (ValueError, TypeError):
        return None
