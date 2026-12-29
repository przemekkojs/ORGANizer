"""Validation helpers for ProfileStore (no file access, no Qt)."""

import re
from typing import Any


class ProfileStorageError(ValueError):
    pass
from organizer.models.serialization import _read_aux_states, _read_divisionals


def validate_combination_file(
    store: Any, data: dict[str, Any], profile_id: str
) -> None:
    if data.get("version") not in store.SUPPORTED_VERSIONS or data.get("profile_id") != profile_id:
        raise ProfileStorageError(
            "Combination data belongs to another profile or version"
        )
    store._validate_slots(data.get("slots"))


def validate_slots(store: Any, slots: Any) -> None:
    if (
        not isinstance(slots, list)
        or len(slots) != store.COMBINATION_COUNT
    ):
        raise ProfileStorageError(
            f"Combination data must contain exactly "
            f"{store.COMBINATION_COUNT} slots"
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
                or coupler.get("mode", "all") not in ("all", "bass", "melody")
                or not isinstance(coupler.get("state"), bool)
            ):
                raise ProfileStorageError(
                    f"Invalid coupler state in combination slot {number}"
                )
        try:  # optional (additive): missing = no divisionals
            _read_divisionals(slot.get("divisionals", []))
        except ValueError as exc:
            raise ProfileStorageError(
                f"Invalid divisional in combination slot {number}"
            ) from exc
        # Optional (additive, no version bump): missing = every tremolo off.
        tremolo_states = slot.get("tremolo_states", [])
        if not isinstance(tremolo_states, list) or any(
            not isinstance(tremolo, dict)
            or not isinstance(tremolo.get("keyboard_id"), str)
            or not tremolo["keyboard_id"]
            or not isinstance(tremolo.get("state"), bool)
            for tremolo in tremolo_states
        ):
            raise ProfileStorageError(
                f"Invalid tremolo state in combination slot {number}"
            )
        try:  # optional (additive): missing = every switch off
            _read_aux_states(slot.get("aux_states", []), "combination aux")
        except ValueError as exc:
            raise ProfileStorageError(
                f"Invalid switch state in combination slot {number}"
            ) from exc


def required_id(data: dict[str, Any], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{32}", value):
        raise ProfileStorageError(f"Invalid {key}")
    return value


def required_string(data: dict[str, Any], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ProfileStorageError(f"Invalid {key}")
    return value


def validate_id(value: str, kind: str) -> None:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{32}", value):
        raise ProfileStorageError(f"Invalid {kind} identifier")


def required_name(value: Any, kind: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ProfileStorageError(f"A {kind} name is required")
    return value.strip()
