"""Dict/JSON parsing and serialisation helpers for organ_objects.

Import-cycle note: this module imports the dataclasses from organ_objects at
top level, and organ_objects imports these helpers only at its *end* (after
every dataclass is defined).  Because organizer/models/__init__.py imports
organ_objects first, importing this module directly also loads organ_objects
completely before this module body runs.  Do not move the import in
organ_objects to the top of that module.
"""

import logging
import math
from typing import Any

from midi.switches import DEFAULT_TYPE
from sound.expression import (DEFAULT_SWELL_DEPTH_DB, DEFAULT_SWELL_SHAPE,
                              MAX_SWELL_DEPTH_DB, SWELL_SHAPES)
from organizer.models.aux_registers import is_set_id
from organizer.models.sample_ref import read_sample_ref
from organizer.models.synth_data import clean_overrides
from organizer.models.voice_types import VoiceType, normalize_footage
from organizer.models.organ_objects import (
    CombinationPreset,
    ControllerObject,
    CrescendoStage,
    MAX_COMBINATIONS,
    MAX_CRESCENDO_STAGES,
    MidiControlAssignment,
    default_host_confirms,
    RegisterGeneral,
    SwitchOutput,
    TREMOLO_DEPTH_RANGE,
    TREMOLO_RATE_RANGE,
    Tremolo,
    Voice,
    _width,
    is_default_on_coupler,
    DIVISIONALS_PER_KEYBOARD,
    EDGE_COUPLER_MODES,
    Divisional,
)

# Keep the original logger name so log records are unchanged.
logger = logging.getLogger("organizer.models.organ_objects")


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
        result["host_confirms"] = item.host_confirms
        if (item.cc_min, item.cc_max) != (0, 127):
            result["cc_min"], result["cc_max"] = item.cc_min, item.cc_max
        if item.swell_depth_db != DEFAULT_SWELL_DEPTH_DB:
            result["swell_depth_db"] = item.swell_depth_db
        if item.swell_shape != DEFAULT_SWELL_SHAPE:
            result["swell_shape"] = item.swell_shape
    return result


def _device_string(data: dict[str, Any], key: str) -> str:
    """A device id; the empty string means "no device yet"."""
    value = data.get(key)
    if not isinstance(value, str):
        raise ValueError(f"Invalid {key} value")
    return value


def _read_controller(
    data: Any, *, combination: bool = False, allow_unassigned: bool = False
) -> ControllerObject | None:
    if data is None:
        return None
    if not isinstance(data, dict):
        raise ValueError("Invalid MIDI controller object")
    cc = 11 if combination else _integer(data, "cc", minimum=0, maximum=127)
    cc_min = _integer(data, "cc_min", minimum=0, maximum=127) if "cc_min" in data else 0
    cc_max = _integer(data, "cc_max", minimum=0, maximum=127) if "cc_max" in data else 127
    if cc_min >= cc_max:
        cc_min, cc_max = 0, 127
    depth = data.get("swell_depth_db")
    if (isinstance(depth, bool) or not isinstance(depth, (int, float))
            or not 0 <= depth <= MAX_SWELL_DEPTH_DB):
        depth = DEFAULT_SWELL_DEPTH_DB
    shape = data.get("swell_shape")
    if shape not in SWELL_SHAPES:
        shape = DEFAULT_SWELL_SHAPE
    return ControllerObject(
        swell_depth_db=float(depth),
        swell_shape=shape,
        cc_min=cc_min,
        cc_max=cc_max,
        object_id=_required_string(data, "id"),
        name=_required_string(data, "name"),
        device_id=(
            _device_string(data, "device_id")
            if allow_unassigned
            else _required_string(data, "device_id")
        ),
        cc=cc,
        value=_integer(data, "value", minimum=0, maximum=127),
        active=_boolean(data, "active", True),
        inverted=_boolean(data, "inverted", False),
        host_confirms=_boolean(data, "host_confirms", False),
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
            key = _read_coupler_key(action)
            if key in coupler_actions:
                raise ValueError("Duplicate Crescendo coupler route")
            coupler_actions[key] = _action_state(action.get("state"))

        stages.append(
            CrescendoStage(
                stage_id=stage_id,
                voice_actions=voice_actions,
                coupler_actions=coupler_actions,
                tremolo_actions=_read_tremolo_states(
                    item.get("tremolo_actions", []), "Crescendo tremolo"
                ),
                aux_actions=_read_aux_states(
                    item.get("aux_actions", []), "Crescendo aux"
                ),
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
            key = _read_coupler_key(action)
            if key in coupler_states:
                raise ValueError("Duplicate combination coupler route")
            coupler_states[key] = _boolean(action, "state", False)

        presets[number] = CombinationPreset(
            voice_states,
            coupler_states,
            _read_tremolo_states(
                item.get("tremolo_states", []), "combination tremolo"
            ),
            _read_divisionals(item.get("divisionals", [])),
            _read_aux_states(item.get("aux_states", []), "combination aux"),
        )
    return presets


def _read_coupler_mode(record: dict[str, Any]) -> str:
    """Optional "mode" of a coupler record: missing = a plain coupler."""
    mode = record.get("mode", "all")
    if mode not in ("all", *EDGE_COUPLER_MODES):
        raise ValueError(f"Unsupported coupler mode: {mode}")
    return mode


def _read_coupler_key(record: dict[str, Any]) -> tuple:
    key = (
        _required_string(record, "source_id"),
        _required_string(record, "destination_id"),
        _integer(record, "octave_shift", minimum=-127, maximum=127),
    )
    mode = _read_coupler_mode(record)
    return key if mode == "all" else (*key, mode)


def _coupler_key_record(key: tuple) -> dict[str, Any]:
    record = {"source_id": key[0], "destination_id": key[1], "octave_shift": key[2]}
    if len(key) > 3:
        record["mode"] = key[3]
    return record


def _divisional_records(
    divisionals: dict[tuple[str, int], Divisional],
) -> dict[str, list]:
    """The optional "divisionals" entry of a preset or slot record."""
    if not divisionals:
        return {}
    return {"divisionals": [
        {
            "keyboard_id": keyboard_id,
            "index": index,
            "voice_states": [
                {"voice_id": voice_id, "state": state}
                for voice_id, state in sorted(item.voice_states.items())
            ],
            "tremolo": item.tremolo,
            **_aux_records("aux_states", item.aux_states),
        }
        for (keyboard_id, index), item in sorted(divisionals.items())
    ]}


def _read_divisionals(value: Any) -> dict[tuple[str, int], Divisional]:
    result: dict[tuple[str, int], Divisional] = {}
    for item in _list_of_dicts(value, "divisionals"):
        key = (
            _required_string(item, "keyboard_id"),
            _integer(item, "index", minimum=0, maximum=DIVISIONALS_PER_KEYBOARD - 1),
        )
        if key in result:
            raise ValueError("Duplicate divisional")
        voice_states: dict[int, bool] = {}
        for action in _list_of_dicts(item.get("voice_states", []), "divisional voice states"):
            voice_id = _integer(action, "voice_id", minimum=0, maximum=255)
            voice_states[voice_id] = _boolean(action, "state", False)
        result[key] = Divisional(
            voice_states, _boolean(item, "tremolo", False),
            _read_aux_states(item.get("aux_states", []), "divisional aux"),
        )
    return result


def _read_generals(
    value: Any,
    voice_ids: set[int],
    coupler_keys: set[tuple[str, str, int]],
    keyboard_ids: set[str] | None = None,
    aux_keys: list[str] | None = None,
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
            key = _read_coupler_key(action)
            if key in coupler_states:
                raise ValueError("Duplicate General coupler route")
            if key not in coupler_keys:
                raise ValueError("General references an unknown coupler")
            coupler_states[key] = _boolean(action, "state", False)

        tremolo_states = _read_tremolo_states(
            item.get("tremolo_states", []), "General tremolo"
        )
        aux_states = _read_aux_states(item.get("aux_states", []), "General aux")
        generals.append(
            RegisterGeneral(
                general_id,
                name,
                {
                    voice_id: voice_states.get(voice_id, False)
                    for voice_id in voice_ids
                },
                {
                    key: coupler_states.get(key, is_default_on_coupler(key))
                    for key in coupler_keys
                },
                {
                    keyboard_id: tremolo_states.get(keyboard_id, False)
                    for keyboard_id in sorted(keyboard_ids or ())
                },
                {key: aux_states.get(key, False) for key in aux_keys or ()},
            )
        )
    return generals


def _read_tremolo_states(value: Any, label: str) -> dict[str, bool]:
    """``[{"keyboard_id", "state"}]`` -> {keyboard_id: state}. Missing = none
    stored (all off); entries of unknown keyboards are dropped by the route
    sync, not rejected (a keyboard removal leaves them in other sets)."""
    states: dict[str, bool] = {}
    for action in _list_of_dicts(value, f"{label} states"):
        keyboard_id = _required_string(action, "keyboard_id")
        if keyboard_id in states:
            raise ValueError(f"Duplicate {label} keyboard: {keyboard_id}")
        states[keyboard_id] = _boolean(action, "state", False)
    return states


def _tremolo_records(key: str, states: dict[str, bool]) -> dict[str, Any]:
    """``{key: [...]}`` with the tremolos that are on; empty when none is
    (additive format: a missing key reads as all off)."""
    records = [
        {"keyboard_id": keyboard_id, "state": True}
        for keyboard_id, state in states.items()
        if state
    ]
    return {key: records} if records else {}


def _read_aux_states(value: Any, label: str) -> dict[str, bool]:
    """``[{"key", "state"}]`` -> {key: state}; like the tremolo records, keys
    of removed keyboards are dropped later, not rejected."""
    states: dict[str, bool] = {}
    for action in _list_of_dicts(value, f"{label} states"):
        key = _required_string(action, "key")
        if key in states:
            raise ValueError(f"Duplicate {label} switch: {key}")
        states[key] = _boolean(action, "state", False)
    return states


def _aux_records(name: str, states: dict[str, bool]) -> dict[str, Any]:
    """``{name: [...]}`` with the switches that are on; empty when none is."""
    records = [{"key": key, "state": True} for key, state in states.items() if state]
    return {name: records} if records else {}


def _section_records(state: Any) -> dict[str, Any]:
    """The hand state of the section's switches and what was changed on its
    voices; empty when everything is off and default."""
    switches = [
        {
            "key": key,
            "enabled": register.enabled,
            "crescendo_enabled": register.crescendo_enabled,
        }
        for key, register in state.aux.items()
        if register.enabled or register.crescendo_enabled
    ]
    voices = []
    for voice_id, voice in sorted(state.fixed_voices.items()):
        changed = {
            **({"synth": dict(voice.synth)} if voice.synth else {}),
            **({"width": voice.width} if voice.width else {}),
            **({"sample": voice.sample.to_dict()} if voice.sample else {}),
            **({"percussion": voice.percussion} if voice.percussion else {}),
        }
        if changed:
            voices.append({"id": voice_id, **changed})
    return {
        **({"aux": switches} if switches else {}),
        **({"fixed_voices": voices} if voices else {}),
    }


def _read_section(state: Any, data: dict[str, Any]) -> None:
    """Apply ``_section_records``; unknown switches and voices are dropped."""
    for item in _list_of_dicts(data.get("aux", []), "aux"):
        register = state.aux.get(_required_string(item, "key"))
        if register is not None:
            register.enabled = _boolean(item, "enabled", False)
            register.crescendo_enabled = _boolean(item, "crescendo_enabled", False)
    for item in _list_of_dicts(data.get("fixed_voices", []), "fixed_voices"):
        voice = state.fixed_voices.get(item.get("id"))
        if voice is not None:
            voice.synth = clean_overrides(item.get("synth"))
            voice.width = _width(item.get("width"))
            voice.sample = read_sample_ref(item.get("sample"))
            percussion = item.get("percussion")
            voice.percussion = percussion if is_set_id(percussion) else None


def _action_state(value: Any) -> bool:
    if value is not None and not isinstance(value, bool):
        raise ValueError("Invalid Crescendo routing state")
    return value is True

def _read_switch_output(value: Any) -> SwitchOutput | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError("Invalid MIDI output")
    return SwitchOutput(
        value.get("kind"), value.get("channel", 1), value.get("number", 0)
    )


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
        device_ids_value = item.get("device_ids")
        if device_ids_value is None:
            device_ids = None
        else:
            device_ids = _string_list(
                device_ids_value, "MIDI assignment device identifiers"
            )
            if not device_ids or len(device_ids) != len(set(device_ids)):
                raise ValueError("Invalid MIDI assignment device identifiers")
        host_confirms = _boolean(
            item, "host_confirms", default_host_confirms(control_id)
        )
        assignment = MidiControlAssignment(
            item.get("channel"),
            item.get("note"),
            device_ids,
            host_confirms,
            type=item.get("type", DEFAULT_TYPE),
            input_channel=item.get("input_channel"),
            number=item.get("number"),
            sysex=item.get("sysex"),
            output=_read_switch_output(item.get("output")),
        )
        assignment.validate()
        assignments[control_id] = assignment
    return assignments


def _tremolo_value(value: Any, bounds: tuple[float, float]) -> float | None:
    """A stored tremolo number: unusable = unset, out of range = clamped."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        value = float(value)
    except OverflowError:  # an integer too large for a float
        return None
    if not math.isfinite(value):
        return None
    low, high = bounds
    return float(min(high, max(low, value)))


def _read_tremolos(value: Any, keyboard_ids: set[str]) -> dict[str, Tremolo]:
    """Stored tremolos of known keyboards (missing list = none stored)."""
    tremolos: dict[str, Tremolo] = {}
    for item in _list_of_dicts(value, "tremolos"):
        keyboard_id = _required_string(item, "keyboard_id")
        if keyboard_id in tremolos:
            raise ValueError(f"Duplicate tremolo for keyboard {keyboard_id}")
        if keyboard_id not in keyboard_ids:
            raise ValueError("Tremolo references an unknown keyboard")
        tremolos[keyboard_id] = Tremolo(
            keyboard_id=keyboard_id,
            enabled=_boolean(item, "enabled", False),
            crescendo_enabled=_boolean(item, "crescendo_enabled", False),
            rate_hz=_tremolo_value(item.get("rate_hz"), TREMOLO_RATE_RANGE),
            depth_cents=_tremolo_value(item.get("depth_cents"), TREMOLO_DEPTH_RANGE),
        )
    return tremolos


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


def _voice_type(value: Any) -> VoiceType:
    if value is None:
        return VoiceType.PRINCIPAL
    try:
        return VoiceType(value)
    except ValueError as exc:
        raise ValueError(f"Invalid voice type: {value!r}") from exc


def _footage(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("Invalid footage value")
    return normalize_footage(value)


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
        # LOG: logger.warning(
        # LOG:     "Preserving invalid legacy MIDI bytes as unused migration metadata"
        # LOG: )
        pass  # LOG: placeholder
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
