"""Module-level helpers shared by OrganService and its components."""
import uuid
from typing import Any

from midi.constants import COUPLER_LOGICAL_CHANNEL
from organizer.models import MAX_COMBINATIONS, voice_label


def new_id() -> str:
    return str(uuid.uuid4())


def stable_endpoint_id(direction: str, name: str | None) -> str | None:
    return f"rtmidi:{direction}:{name}" if name is not None else None


def validate_combination_number(number: int) -> None:
    if (
        not isinstance(number, int)
        or isinstance(number, bool)
        or not 0 <= number < MAX_COMBINATIONS
    ):
        raise ValueError(
            f"Combination number must be between 0 and {MAX_COMBINATIONS - 1}"
        )


def required_name(name: str) -> str:
    name = name.strip()
    if not name:
        raise ValueError("An object name is required")
    return name


def string(data: dict[str, Any], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str):
        raise ValueError(f"Invalid {key}")
    return value


def optional_string(value: Any) -> str | None:
    if value is not None and not isinstance(value, str):
        raise ValueError("Invalid MIDI port name")
    return value


def device_scopes_overlap(
    first: list[str] | None, second: list[str] | None
) -> bool:
    return first is None or second is None or bool(set(first) & set(second))


def protocol_key_owner(state: Any, channel: int, note: int) -> str | None:
    """Name the voice/coupler whose fixed protocol note is ``channel``/``note``.

    Voices use logical channels 14/15, couplers channel 12 (CLAUDE.md).
    """
    for voice in state.voices.values():
        if (voice.midi_channel, voice.midi_note) == (channel, note):
            return f"voice {voice_label(voice)}"
    if channel == COUPLER_LOGICAL_CHANNEL:
        for coupler in state.couplers:
            if coupler.midi_note == note:
                return f"coupler {coupler.midi_note}"
    return None
