"""Which profiles use which library voices (Qt-free)."""
from __future__ import annotations

from pathlib import Path

from organizer.services.profile_store import ProfileStore


def profiles_using(profile_directory: Path,
                   library_voice_ids: set[str]) -> dict[str, list[str]]:
    """Profile name -> names of its voices that reference one of the library voices.

    Unreadable profiles are skipped."""
    store = ProfileStore(profile_directory)
    used: dict[str, list[str]] = {}
    try:
        profiles = store.list_profiles()
    except OSError:
        return {}
    for item in profiles:
        try:
            state = store.load_profile(item["profile_id"])["state"]
            voices = state.get("voices") or []
            names = [voice.get("name", "?") for voice in voices
                     if isinstance(voice, dict)
                     and isinstance(voice.get("sample"), dict)
                     and voice["sample"].get("voice_id") in library_voice_ids]
        except Exception:  # noqa: BLE001 - one broken profile must not hide the others
            continue
        if names:
            used[item["name"]] = names
    return used
