import logging
import json
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

MAX_ORGAN_KEYBOARDS = 6
MAX_COMBINATIONS = 10000
COUPLER_NOTES_PER_DESTINATION = 21
_COUPLER_SHIFT_NOTE_OFFSETS = {0: 0, 12: 1, -12: 2}


@dataclass
class OrganKeyboard:
    object_id: str
    name: str
    keyboard_type: str
    device_id: str
    channel: int
    voice_ids: list[int] | None = None
    coupler_slot: int = 0


@dataclass
class ControllerObject:
    object_id: str
    name: str
    device_id: str
    cc: int = 11
    value: int = 0
    active: bool = True
    inverted: bool = False


@dataclass
class MidiControlAssignment:
    channel: int
    note: int
    device_ids: list[str] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "channel": self.channel,
            "note": self.note,
            "device_ids": self.device_ids,
        }


@dataclass
class GeneralSwellObject(ControllerObject):
    swell_ids: list[str] = field(default_factory=list)


@dataclass
class Voice:
    voice_id: int
    name: str
    enabled: bool = False
    legacy_midi_message: object | None = None
    crescendo_enabled: bool = False
    general_enabled: bool | None = field(default=None, repr=False, compare=False)

    @property
    def is_enabled(self) -> bool:
        if self.general_enabled is not None:
            return self.general_enabled
        return self.enabled or self.crescendo_enabled

    @property
    def midi_channel(self) -> int:
        return 14 + self.voice_id // 128

    @property
    def midi_note(self) -> int:
        return self.voice_id % 128


@dataclass
class Coupler:
    source_id: str
    destination_id: str
    octave_shift: int
    enabled: bool = False
    crescendo_enabled: bool = False
    source_slot: int = 0
    destination_slot: int = 0
    general_enabled: bool | None = field(default=None, repr=False, compare=False)

    @property
    def key(self) -> tuple[str, str, int]:
        return self.source_id, self.destination_id, self.octave_shift

    @property
    def is_enabled(self) -> bool:
        if self.general_enabled is not None:
            return self.general_enabled
        return self.enabled or self.crescendo_enabled

    @property
    def midi_note(self) -> int:
        return coupler_midi_note(
            self.source_slot, self.destination_slot, self.octave_shift
        )


MAX_CRESCENDO_STAGES = 128


@dataclass
class CrescendoStage:
    stage_id: str
    voice_actions: dict[int, bool] = field(default_factory=dict)
    coupler_actions: dict[tuple[str, str, int], bool] = field(default_factory=dict)


@dataclass
class CombinationPreset:
    voice_states: dict[int, bool] = field(default_factory=dict)
    coupler_states: dict[tuple[str, str, int], bool] = field(default_factory=dict)


@dataclass
class RegisterGeneral:
    general_id: str
    name: str
    voice_states: dict[int, bool] = field(default_factory=dict)
    coupler_states: dict[tuple[str, str, int], bool] = field(default_factory=dict)


@dataclass
class OrganState:
    keyboards: list[OrganKeyboard] = field(default_factory=list)
    voices: dict[int, Voice] = field(default_factory=dict)
    combinations: ControllerObject | None = None
    crescendo: ControllerObject | None = None
    swells: list[ControllerObject] = field(default_factory=list)
    general_swells: list[GeneralSwellObject] = field(default_factory=list)
    couplers: list[Coupler] = field(default_factory=list)
    crescendo_stages: list[CrescendoStage] = field(default_factory=list)
    combination_presets: dict[int, CombinationPreset] = field(default_factory=dict)
    selected_combination: int = 0
    generals: list[RegisterGeneral] = field(default_factory=list)
    midi_assignments: dict[str, MidiControlAssignment] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "midi_assignments": {
                control_id: assignment.to_dict()
                for control_id, assignment in self.midi_assignments.items()
            },
            "keyboards": [
                {
                    "id": item.object_id,
                    "name": item.name,
                    "type": item.keyboard_type,
                    "device_id": item.device_id,
                    "channel": item.channel,
                    "coupler_slot": item.coupler_slot,
                    "voice_ids": (
                        None
                        if item.voice_ids is None
                        else item.voice_ids
                    ),
                }
                for item in self.keyboards
            ],
            "voices": [
                {
                    "id": voice.voice_id,
                    "name": voice.name,
                    "enabled": voice.enabled,
                    "crescendo_enabled": voice.crescendo_enabled,
                    "legacy_midi_message": voice.legacy_midi_message,
                }
                for voice in self.voices.values()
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
                    "crescendo_enabled": item.crescendo_enabled,
                }
                for item in self.couplers
            ],
            "crescendo_stages": [
                {
                    "id": stage.stage_id,
                    "voice_actions": [
                        {"voice_id": voice_id, "state": state}
                        for voice_id, state in stage.voice_actions.items()
                    ],
                    "coupler_actions": [
                        {
                            "source_id": key[0],
                            "destination_id": key[1],
                            "octave_shift": key[2],
                            "state": state,
                        }
                        for key, state in stage.coupler_actions.items()
                    ],
                }
                for stage in self.crescendo_stages
            ],
            "combination_presets": [
                {
                    "number": number,
                    "voice_states": [
                        {"voice_id": voice_id, "state": state}
                        for voice_id, state in preset.voice_states.items()
                    ],
                    "coupler_states": [
                        {
                            "source_id": key[0],
                            "destination_id": key[1],
                            "octave_shift": key[2],
                            "state": state,
                        }
                        for key, state in preset.coupler_states.items()
                    ],
                }
                for number, preset in sorted(self.combination_presets.items())
            ],
            "selected_combination": self.selected_combination,
            "generals": [
                {
                    "id": general.general_id,
                    "name": general.name,
                    "voice_states": [
                        {"voice_id": voice_id, "state": state}
                        for voice_id, state in general.voice_states.items()
                    ],
                    "coupler_states": [
                        {
                            "source_id": key[0],
                            "destination_id": key[1],
                            "octave_shift": key[2],
                            "state": state,
                        }
                        for key, state in general.coupler_states.items()
                    ],
                }
                for general in self.generals
            ],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "OrganState":
        voice_registry: dict[int, Voice] = {}
        keyboards = []
        raw_keyboards = _list_of_dicts(data.get("keyboards", []), "keyboards")
        if len(raw_keyboards) > MAX_ORGAN_KEYBOARDS:
            raise ValueError(
                f"Organ configurations support at most "
                f"{MAX_ORGAN_KEYBOARDS} keyboards"
            )
        used_coupler_slots: set[int] = set()
        global_voices_data = data.get("voices")
        if global_voices_data is not None:
            for item in _list_of_dicts(global_voices_data, "voices"):
                voice_id = _integer(item, "id", minimum=0, maximum=255)
                if voice_id in voice_registry:
                    raise ValueError(f"Duplicate voice ID: {voice_id}")
                voice_registry[voice_id] = Voice(
                    voice_id=voice_id,
                    name=_required_string(item, "name"),
                    enabled=_boolean(item, "enabled", False),
                    crescendo_enabled=_boolean(
                        item, "crescendo_enabled", False
                    ),
                    legacy_midi_message=_preserve_legacy_midi_message(
                        item.get("legacy_midi_message")
                    ),
                )

        used_legacy_ids: set[str] = set()
        legacy_migrated = False
        for item in raw_keyboards:
            if "voice_ids" in item:
                voice_ids_data = item.get("voice_ids")
                voice_ids = (
                    None
                    if voice_ids_data is None
                    else _voice_id_list(voice_ids_data)
                )
            elif "voices" in item:
                legacy_migrated = True
                legacy_voices = item.get("voices")
                voice_ids = None if legacy_voices is None else []
                if legacy_voices is not None:
                    for legacy_voice in _list_of_dicts(legacy_voices, "voices"):
                        legacy_id = _required_string(legacy_voice, "id")
                        if legacy_id in used_legacy_ids:
                            logger.warning(
                                "Duplicate legacy voice identifier %r; migrating "
                                "each section entry as a distinct voice",
                                legacy_id,
                            )
                        used_legacy_ids.add(legacy_id)
                        voice_id = _lowest_available_voice_id(voice_registry)
                        if voice_id is None:
                            raise ValueError(
                                "Legacy configuration contains more than 256 voices"
                            )
                        raw_message = legacy_voice.get("midi_message")
                        message = _preserve_legacy_midi_message(raw_message)
                        voice_registry[voice_id] = Voice(
                            voice_id=voice_id,
                            name=_required_string(legacy_voice, "name"),
                            enabled=_boolean(legacy_voice, "enabled", False),
                            legacy_midi_message=message,
                        )
                        voice_ids.append(voice_id)
            else:
                voice_ids = None
            if "coupler_slot" in item:
                coupler_slot = _integer(
                    item,
                    "coupler_slot",
                    minimum=0,
                    maximum=MAX_ORGAN_KEYBOARDS - 1,
                )
            else:
                coupler_slot = next(
                    slot
                    for slot in range(MAX_ORGAN_KEYBOARDS)
                    if slot not in used_coupler_slots
                )
            if coupler_slot in used_coupler_slots:
                raise ValueError(f"Duplicate coupler keyboard slot: {coupler_slot}")
            used_coupler_slots.add(coupler_slot)
            keyboards.append(
                OrganKeyboard(
                    object_id=_required_string(item, "id"),
                    name=_required_string(item, "name"),
                    keyboard_type=_required_string(item, "type"),
                    device_id=_required_string(item, "device_id"),
                    channel=_integer(item, "channel", minimum=1, maximum=16),
                    voice_ids=voice_ids,
                    coupler_slot=coupler_slot,
                )
            )

        for keyboard in keyboards:
            if keyboard.voice_ids is not None:
                for voice_id in keyboard.voice_ids:
                    if voice_id not in voice_registry:
                        raise ValueError(
                            f"Keyboard references unknown voice ID: {voice_id}"
                        )
        if legacy_migrated:
            logger.info(
                "Migrated legacy per-keyboard voices to the global voice registry; "
                "legacy MIDI bytes are retained as metadata and are no longer used."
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

        keyboard_slots = {
            keyboard.object_id: keyboard.coupler_slot for keyboard in keyboards
        }
        couplers = []
        for item in _list_of_dicts(data.get("couplers", []), "couplers"):
            source_id = _required_string(item, "source_id")
            destination_id = _required_string(item, "destination_id")
            if (
                source_id not in keyboard_slots
                or destination_id not in keyboard_slots
            ):
                raise ValueError("Coupler references an unknown keyboard")
            couplers.append(
                Coupler(
                    source_id=source_id,
                    destination_id=destination_id,
                    octave_shift=_integer(
                        item, "octave_shift", minimum=-127, maximum=127
                    ),
                    enabled=_boolean(item, "enabled", False),
                    crescendo_enabled=_boolean(
                        item, "crescendo_enabled", False
                    ),
                    source_slot=keyboard_slots[source_id],
                    destination_slot=keyboard_slots[destination_id],
                )
            )
        crescendo_stages = _read_crescendo_stages(
            data.get("crescendo_stages", [])
        )
        combination_presets = _read_combination_presets(
            data.get("combination_presets", [])
        )
        selected_combination = _integer(
            {
                "selected_combination": data.get(
                    "selected_combination", 0
                )
            },
            "selected_combination",
            minimum=0,
            maximum=MAX_COMBINATIONS - 1,
        )
        coupler_keys = {coupler.key for coupler in couplers}
        generals = _read_generals(
            data.get("generals", []),
            set(voice_registry),
            coupler_keys,
        )
        midi_assignments = _read_midi_assignments(
            data.get("midi_assignments", {})
        )
        return cls(
            keyboards=keyboards,
            voices=voice_registry,
            combinations=combinations,
            crescendo=crescendo,
            swells=[item for item in swells if item is not None],
            general_swells=general_swells,
            couplers=couplers,
            crescendo_stages=crescendo_stages,
            combination_presets=combination_presets,
            selected_combination=selected_combination,
            generals=generals,
            midi_assignments=midi_assignments,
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
    if not combination:
        result["cc"] = item.cc
    return result


def _read_controller(
    data: Any, *, combination: bool = False
) -> ControllerObject | None:
    if data is None:
        return None
    if not isinstance(data, dict):
        raise ValueError("Invalid MIDI controller object")
    cc = 11 if combination else _integer(data, "cc", minimum=0, maximum=127)
    return ControllerObject(
        object_id=_required_string(data, "id"),
        name=_required_string(data, "name"),
        device_id=_required_string(data, "device_id"),
        cc=cc,
        value=_integer(data, "value", minimum=0, maximum=127),
        active=_boolean(data, "active", True),
        inverted=_boolean(data, "inverted", False),
    )


def _read_crescendo_stages(value: Any) -> list[CrescendoStage]:
    records = _list_of_dicts(value, "crescendo_stages")
    if len(records) > MAX_CRESCENDO_STAGES:
        raise ValueError(
            f"Crescendo configuration cannot contain more than "
            f"{MAX_CRESCENDO_STAGES} stages"
        )

    stages = []
    stage_ids: set[str] = set()
    for item in records:
        stage_id = _required_string(item, "id")
        if stage_id in stage_ids:
            raise ValueError(f"Duplicate Crescendo stage ID: {stage_id}")
        stage_ids.add(stage_id)

        voice_actions: dict[int, bool] = {}
        for action in _list_of_dicts(item.get("voice_actions", []), "voice_actions"):
            voice_id = _integer(action, "voice_id", minimum=0, maximum=255)
            if voice_id in voice_actions:
                raise ValueError(f"Duplicate Crescendo voice ID: {voice_id}")
            voice_actions[voice_id] = _action_state(action.get("state"))

        coupler_actions: dict[tuple[str, str, int], bool] = {}
        for action in _list_of_dicts(
            item.get("coupler_actions", []), "coupler_actions"
        ):
            key = (
                _required_string(action, "source_id"),
                _required_string(action, "destination_id"),
                _integer(action, "octave_shift", minimum=-127, maximum=127),
            )
            if key in coupler_actions:
                raise ValueError("Duplicate Crescendo coupler route")
            coupler_actions[key] = _action_state(action.get("state"))

        stages.append(
            CrescendoStage(
                stage_id=stage_id,
                voice_actions=voice_actions,
                coupler_actions=coupler_actions,
            )
        )
    return stages


def _read_combination_presets(
    value: Any,
) -> dict[int, CombinationPreset]:
    records = _list_of_dicts(value, "combination_presets")
    if len(records) > MAX_COMBINATIONS:
        raise ValueError(
            f"Configuration cannot contain more than {MAX_COMBINATIONS} combinations"
        )

    presets: dict[int, CombinationPreset] = {}
    for item in records:
        number = _integer(
            item, "number", minimum=0, maximum=MAX_COMBINATIONS - 1
        )
        if number in presets:
            raise ValueError(f"Duplicate combination number: {number}")

        voice_states: dict[int, bool] = {}
        for action in _list_of_dicts(
            item.get("voice_states", []), "combination voice states"
        ):
            voice_id = _integer(action, "voice_id", minimum=0, maximum=255)
            if voice_id in voice_states:
                raise ValueError(f"Duplicate combination voice ID: {voice_id}")
            voice_states[voice_id] = _boolean(action, "state", False)

        coupler_states: dict[tuple[str, str, int], bool] = {}
        for action in _list_of_dicts(
            item.get("coupler_states", []), "combination coupler states"
        ):
            key = (
                _required_string(action, "source_id"),
                _required_string(action, "destination_id"),
                _integer(action, "octave_shift", minimum=-127, maximum=127),
            )
            if key in coupler_states:
                raise ValueError("Duplicate combination coupler route")
            coupler_states[key] = _boolean(action, "state", False)

        presets[number] = CombinationPreset(voice_states, coupler_states)
    return presets


def _read_generals(
    value: Any,
    voice_ids: set[int],
    coupler_keys: set[tuple[str, str, int]],
) -> list[RegisterGeneral]:
    records = _list_of_dicts(value, "generals")
    generals = []
    general_ids: set[str] = set()
    for item in records:
        general_id = _required_string(item, "id")
        if general_id in general_ids:
            raise ValueError(f"Duplicate General ID: {general_id}")
        general_ids.add(general_id)
        name = _required_string(item, "name")
        if not name.strip():
            raise ValueError("General name cannot be empty")

        voice_states: dict[int, bool] = {}
        for action in _list_of_dicts(
            item.get("voice_states", []), "General voice states"
        ):
            voice_id = _integer(action, "voice_id", minimum=0, maximum=255)
            if voice_id in voice_states:
                raise ValueError(f"Duplicate General voice ID: {voice_id}")
            if voice_id not in voice_ids:
                raise ValueError(f"General references unknown voice ID: {voice_id}")
            voice_states[voice_id] = _boolean(action, "state", False)

        coupler_states: dict[tuple[str, str, int], bool] = {}
        for action in _list_of_dicts(
            item.get("coupler_states", []), "General coupler states"
        ):
            key = (
                _required_string(action, "source_id"),
                _required_string(action, "destination_id"),
                _integer(action, "octave_shift", minimum=-127, maximum=127),
            )
            if key in coupler_states:
                raise ValueError("Duplicate General coupler route")
            if key not in coupler_keys:
                raise ValueError("General references an unknown coupler")
            coupler_states[key] = _boolean(action, "state", False)

        generals.append(
            RegisterGeneral(
                general_id,
                name,
                {
                    voice_id: voice_states.get(voice_id, False)
                    for voice_id in voice_ids
                },
                {
                    key: coupler_states.get(key, False)
                    for key in coupler_keys
                },
            )
        )
    return generals


def _action_state(value: Any) -> bool:
    if value is not None and not isinstance(value, bool):
        raise ValueError("Invalid Crescendo routing state")
    return value is True


def coupler_midi_note(
    source_slot: int, destination_slot: int, octave_shift: int
) -> int:
    try:
        shift_offset = _COUPLER_SHIFT_NOTE_OFFSETS[octave_shift]
    except KeyError as exc:
        raise ValueError("Unsupported coupler octave shift") from exc
    return (
        destination_slot * COUPLER_NOTES_PER_DESTINATION
        + source_slot * len(_COUPLER_SHIFT_NOTE_OFFSETS)
        + shift_offset
    )


def midi_control_id(kind: str, *parts: object) -> str:
    if not kind or ":" in kind:
        raise ValueError("MIDI control type must be a non-empty identifier")
    return f"{kind}:{json.dumps(parts, separators=(',', ':'), ensure_ascii=True)}"


COMBINATION_SET_CONTROL_ID = midi_control_id("combination", "set")

_COMBINATION_TRUNCATIONS = (
    (10, "___0"),
    (100, "__0x"),
    (1000, "_0xx"),
    (0, "0xxx"),
)


def combination_controls() -> dict[str, str]:
    """Ordered {control_id: display name} of every Combinations panel control."""
    controls: dict[str, str] = {}
    for part, label in (
        ("cancel", "Cancel"),
        ("reset", "Reset"),
        ("trigger", "Trigger"),
        ("previous", "-"),
        ("next", "+"),
    ):
        controls[midi_control_id("combination", part)] = (
            f"Combinations: {label}"
        )
    for step in (10, 100, 1000, -10, -100, -1000):
        controls[midi_control_id("combination", "step", step)] = (
            f"Combinations: {step:+d}"
        )
    for divisor, label in _COMBINATION_TRUNCATIONS:
        controls[midi_control_id("combination", "truncate", divisor)] = (
            f"Combinations: {label}"
        )
    for digit in range(10):
        controls[midi_control_id("combination", "digit", digit)] = (
            f"Combinations: {digit}"
        )
    for digit in range(10):
        controls[midi_control_id("combination", "trigger-digit", digit)] = (
            f"Combinations: T{digit}"
        )
    controls[COMBINATION_SET_CONTROL_ID] = "Combinations: Set"
    return controls


def _read_midi_assignments(
    value: Any,
) -> dict[str, MidiControlAssignment]:
    if not isinstance(value, dict):
        raise ValueError("Invalid MIDI control assignments")
    assignments: dict[str, MidiControlAssignment] = {}
    for control_id, item in value.items():
        if not isinstance(control_id, str) or not control_id or not isinstance(
            item, dict
        ):
            raise ValueError("Invalid MIDI control assignment")
        channel = _integer(item, "channel", minimum=1, maximum=16)
        note = _integer(item, "note", minimum=0, maximum=127)
        device_ids_value = item.get("device_ids")
        if device_ids_value is None:
            device_ids = None
        else:
            device_ids = _string_list(
                device_ids_value, "MIDI assignment device identifiers"
            )
            if not device_ids or len(device_ids) != len(set(device_ids)):
                raise ValueError("Invalid MIDI assignment device identifiers")
        assignments[control_id] = MidiControlAssignment(
            channel, note, device_ids
        )
    return assignments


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


def _preserve_legacy_midi_message(value: Any) -> Any:
    if value is None:
        return None
    try:
        _midi_message(value)
    except ValueError:
        logger.warning(
            "Preserving invalid legacy MIDI bytes as unused migration metadata"
        )
    return value


def _voice_id_list(value: Any) -> list[int]:
    if not isinstance(value, list):
        raise ValueError("Invalid voice_ids configuration")
    voice_ids = [
        _integer({"id": item}, "id", minimum=0, maximum=255)
        for item in value
    ]
    if len(voice_ids) != len(set(voice_ids)):
        raise ValueError("Duplicate voice reference in keyboard configuration")
    return voice_ids


def _lowest_available_voice_id(voices: dict[int, Voice]) -> int | None:
    return next((voice_id for voice_id in range(256) if voice_id not in voices), None)


def _string_list(value: Any, label: str) -> list[str]:
    if not isinstance(value, list) or any(
        not isinstance(item, str) for item in value
    ):
        raise ValueError(f"Invalid {label} configuration")
    return value
