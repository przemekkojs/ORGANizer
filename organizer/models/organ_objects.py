from dataclasses import dataclass, field
from typing import Any


@dataclass
class OrganKeyboard:
    object_id: str
    name: str
    keyboard_type: str
    device_id: str
    channel: int
    voices: list["Voice"] | None = None


@dataclass
class ControllerObject:
    object_id: str
    name: str
    device_id: str
    cc: int = 11
    value: int = 0
    active: bool = True
    inverted: bool = False
    note: int = 60


@dataclass
class GeneralSwellObject(ControllerObject):
    swell_ids: list[str] = field(default_factory=list)


@dataclass
class Voice:
    object_id: str
    name: str
    enabled: bool = False
    midi_message: list[int] = field(default_factory=lambda: [0x90, 60, 100])


@dataclass
class Coupler:
    source_id: str
    destination_id: str
    octave_shift: int
    enabled: bool = False

    @property
    def key(self) -> tuple[str, str, int]:
        return self.source_id, self.destination_id, self.octave_shift


@dataclass
class OrganState:
    keyboards: list[OrganKeyboard] = field(default_factory=list)
    combinations: ControllerObject | None = None
    crescendo: ControllerObject | None = None
    swells: list[ControllerObject] = field(default_factory=list)
    general_swells: list[GeneralSwellObject] = field(default_factory=list)
    couplers: list[Coupler] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "keyboards": [
                {
                    "id": item.object_id,
                    "name": item.name,
                    "type": item.keyboard_type,
                    "device_id": item.device_id,
                    "channel": item.channel,
                    "voices": (
                        None
                        if item.voices is None
                        else [
                            {
                                "id": voice.object_id,
                                "name": voice.name,
                                "enabled": voice.enabled,
                                "midi_message": voice.midi_message,
                            }
                            for voice in item.voices
                        ]
                    ),
                }
                for item in self.keyboards
            ],
            "combinations": _controller_to_dict(
                self.combinations, combination=True
            ),
            "crescendo": _controller_to_dict(self.crescendo),
            "swells": [_controller_to_dict(item) for item in self.swells],
            "general_swells": [
                {
                    **_controller_to_dict(item),
                    "swell_ids": item.swell_ids,
                }
                for item in self.general_swells
            ],
            "couplers": [
                {
                    "source_id": item.source_id,
                    "destination_id": item.destination_id,
                    "octave_shift": item.octave_shift,
                    "enabled": item.enabled,
                }
                for item in self.couplers
            ],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "OrganState":
        keyboards = []
        for item in _list_of_dicts(data.get("keyboards", []), "keyboards"):
            voices_data = item.get("voices")
            voices = (
                None
                if voices_data is None
                else [
                    Voice(
                        object_id=_required_string(voice, "id"),
                        name=_required_string(voice, "name"),
                        enabled=_boolean(voice, "enabled", False),
                        midi_message=_midi_message(voice.get("midi_message")),
                    )
                    for voice in _list_of_dicts(voices_data, "voices")
                ]
            )
            keyboards.append(
                OrganKeyboard(
                    object_id=_required_string(item, "id"),
                    name=_required_string(item, "name"),
                    keyboard_type=_required_string(item, "type"),
                    device_id=_required_string(item, "device_id"),
                    channel=_integer(item, "channel", minimum=1, maximum=16),
                    voices=voices,
                )
            )

        combinations = _read_controller(
            data.get("combinations"), combination=True
        )
        crescendo = _read_controller(data.get("crescendo"))
        swells = [
            _read_controller(item)
            for item in _list_of_dicts(data.get("swells", []), "swells")
        ]
        general_swells = []
        for item in _list_of_dicts(data.get("general_swells", []), "general_swells"):
            general = _read_controller(item)
            if general is None:
                raise ValueError("Invalid General Swell object")
            general_swells.append(
                GeneralSwellObject(
                    object_id=general.object_id,
                    name=general.name,
                    device_id=general.device_id,
                    cc=general.cc,
                    value=general.value,
                    active=general.active,
                    inverted=general.inverted,
                    swell_ids=_string_list(item.get("swell_ids", []), "swell_ids"),
                )
            )

        couplers = [
            Coupler(
                source_id=_required_string(item, "source_id"),
                destination_id=_required_string(item, "destination_id"),
                octave_shift=_integer(
                    item, "octave_shift", minimum=-127, maximum=127
                ),
                enabled=_boolean(item, "enabled", False),
            )
            for item in _list_of_dicts(data.get("couplers", []), "couplers")
        ]
        return cls(
            keyboards=keyboards,
            combinations=combinations,
            crescendo=crescendo,
            swells=[item for item in swells if item is not None],
            general_swells=general_swells,
            couplers=couplers,
        )


def _controller_to_dict(
    item: ControllerObject | None, *, combination: bool = False
) -> dict[str, Any] | None:
    if item is None:
        return None
    result = {
        "id": item.object_id,
        "name": item.name,
        "device_id": item.device_id,
        "value": item.value,
        "active": item.active,
        "inverted": item.inverted,
    }
    if combination:
        result["note"] = item.note
    else:
        result["cc"] = item.cc
    return result


def _read_controller(
    data: Any, *, combination: bool = False
) -> ControllerObject | None:
    if data is None:
        return None
    if not isinstance(data, dict):
        raise ValueError("Invalid MIDI controller object")
    note_data = data.get("note", data.get("cc", 60))
    if (
        not isinstance(note_data, int)
        or isinstance(note_data, bool)
        or not 0 <= note_data <= 127
    ):
        raise ValueError("Invalid note value")
    cc = (
        11
        if combination and "cc" not in data
        else _integer(data, "cc", minimum=0, maximum=127)
    )
    return ControllerObject(
        object_id=_required_string(data, "id"),
        name=_required_string(data, "name"),
        device_id=_required_string(data, "device_id"),
        cc=cc,
        value=_integer(data, "value", minimum=0, maximum=127),
        active=_boolean(data, "active", True),
        inverted=_boolean(data, "inverted", False),
        note=note_data if combination else 60,
    )


def _list_of_dicts(value: Any, label: str) -> list[dict[str, Any]]:
    if not isinstance(value, list) or any(
        not isinstance(item, dict) for item in value
    ):
        raise ValueError(f"Invalid {label} configuration")
    return value


def _required_string(data: dict[str, Any], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value:
        raise ValueError(f"Invalid {key} value")
    return value


def _integer(
    data: dict[str, Any], key: str, *, minimum: int, maximum: int
) -> int:
    value = data.get(key)
    if (
        not isinstance(value, int)
        or isinstance(value, bool)
        or not minimum <= value <= maximum
    ):
        raise ValueError(f"Invalid {key} value")
    return value


def _boolean(data: dict[str, Any], key: str, default: bool) -> bool:
    value = data.get(key, default)
    if not isinstance(value, bool):
        raise ValueError(f"Invalid {key} value")
    return value


def _midi_message(value: Any) -> list[int]:
    if (
        not isinstance(value, list)
        or not value
        or any(
            not isinstance(byte, int)
            or isinstance(byte, bool)
            or not 0 <= byte <= 255
            for byte in value
        )
    ):
        raise ValueError("Invalid voice MIDI message")
    return value


def _string_list(value: Any, label: str) -> list[str]:
    if not isinstance(value, list) or any(
        not isinstance(item, str) for item in value
    ):
        raise ValueError(f"Invalid {label} configuration")
    return value
