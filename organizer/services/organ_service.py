import copy
import threading
import uuid
import logging
from pathlib import Path
from typing import Any

from midi.config import ConfigStore
from midi.constants import DEVICE_LOGICAL_CHANNELS, RESERVED_LOGICAL_CHANNELS
from midi.device import MidiDeviceInfo
from organizer.models import (
    CrescendoStage,
    CombinationPreset,
    ControllerObject,
    Coupler,
    GeneralSwellObject,
    MAX_CRESCENDO_STAGES,
    MAX_COMBINATIONS,
    MAX_ORGAN_KEYBOARDS,
    MidiControlAssignment,
    OrganKeyboard,
    OrganState,
    RegisterGeneral,
    Voice,
    combination_controls,
    midi_control_id,
)
from organizer.services.profile_store import ProfileStorageError, ProfileStore

logger = logging.getLogger(__name__)


class OrganService:
    def __init__(self, config_path: str | Path | None = None) -> None:
        if config_path is None:
            config_path = Path.home() / ".organizer" / "organizer.json"
        self._store = ConfigStore(config_path)
        data = self._store.load()
        state = data.get("organizer", {})
        if not isinstance(state, dict):
            raise ValueError("Organizer configuration must be a JSON object")
        self.state = OrganState.from_dict(state) if state else OrganState()
        self.active_general_id: str | None = None
        self._voice_lock = threading.RLock()
        self.device_infos = self._read_device_infos(data.get("midi_devices", []))

        self._regenerate_couplers()
        self._sync_crescendo_routes()
        profile_directory = (
            self._store.path.parent / "profiles"
            if self._store.path is not None
            else Path.home() / ".organizer" / "profiles"
        )
        self.profile_store = ProfileStore(profile_directory)
        self.active_profile_id: str | None = None
        self.active_profile_name: str | None = None
        self._profile_storage_errors: list[str] = []
        self._startup_profile_error: str | None = None
        self._combination_configs: list[dict[str, Any]] = []
        self.active_combination_id: str | None = None
        self._crescendo_configs: list[dict[str, Any]] = []
        self.active_crescendo_id: str | None = None
        try:
            last_used_profile_id = self.profile_store.read_last_used_profile()
            if last_used_profile_id is not None:
                self.load_profile(last_used_profile_id)
        except (ProfileStorageError, ValueError, OSError) as exc:
            self._startup_profile_error = str(exc)
            self._profile_storage_errors.append(self._startup_profile_error)
            logger.warning("Could not load the last-used instrument profile: %s", exc)
        self._profile_storage_errors.extend(self.profile_store.last_errors)

    @property
    def config_path(self) -> Path | None:
        return self._store.path

    def effective_state_snapshot(
        self,
    ) -> tuple[dict[int, bool], dict[tuple[str, str, int], bool]]:
        return (
            {
                voice_id: voice.is_enabled
                for voice_id, voice in self.state.voices.items()
            },
            {coupler.key: coupler.is_enabled for coupler in self.state.couplers},
        )

    def set_midi_assignment(
        self,
        control_id: str,
        assignment: MidiControlAssignment | None,
    ) -> None:
        if control_id not in self.midi_control_ids():
            raise ValueError("Instrument control was not found")
        if assignment is not None:
            if (
                not isinstance(assignment.channel, int)
                or isinstance(assignment.channel, bool)
                or not 1 <= assignment.channel <= 16
                or not isinstance(assignment.note, int)
                or isinstance(assignment.note, bool)
                or not 0 <= assignment.note <= 127
            ):
                raise ValueError("Invalid MIDI control assignment")
            if assignment.device_ids is not None and (
                not assignment.device_ids
                or any(not isinstance(item, str) or not item for item in assignment.device_ids)
                or len(assignment.device_ids) != len(set(assignment.device_ids))
            ):
                raise ValueError("Invalid MIDI assignment device identifiers")

            valid_control_ids = self.midi_control_ids()
            for other_id, other in self.state.midi_assignments.items():
                if (
                    other_id != control_id
                    and other_id in valid_control_ids
                    and other.channel == assignment.channel
                    and other.note == assignment.note
                    and _device_scopes_overlap(
                        other.device_ids, assignment.device_ids
                    )
                ):
                    raise ValueError(
                        "MIDI note is already assigned to another control"
                    )

        previous = self.state.midi_assignments.get(control_id)
        if assignment is None:
            self.state.midi_assignments.pop(control_id, None)
        else:
            self.state.midi_assignments[control_id] = copy.deepcopy(assignment)
        try:
            self.save()
            if self.active_profile_id is not None:
                self._persist_active_profile()
        except Exception:
            if previous is None:
                self.state.midi_assignments.pop(control_id, None)
            else:
                self.state.midi_assignments[control_id] = previous
            raise

    def has_midi_control(self, control_id: str) -> bool:
        return control_id in self.midi_control_ids()

    def set_midi_control_state(self, control_id: str, enabled: bool) -> bool:
        enabled = bool(enabled)
        for voice in self.state.voices.values():
            if control_id == midi_control_id("voice", voice.voice_id):
                return self.set_voice_enabled(voice.voice_id, enabled)

        for coupler in self.state.couplers:
            if control_id == midi_control_id("coupler", *coupler.key):
                previous = coupler.enabled
                if previous != enabled:
                    self.set_coupler(*coupler.key, enabled)
                return previous != enabled

        for general in self.state.generals:
            if control_id == midi_control_id("general", general.general_id):
                return self.set_general_active(general.general_id, enabled)

        controllers = [
            ("Crescendo", self.state.crescendo),
            *(("Swell", item) for item in self.state.swells),
            *(("General Swell", item) for item in self.state.general_swells),
        ]
        for kind, controller in controllers:
            if (
                controller is not None
                and control_id
                == midi_control_id("controller-active", kind, controller.object_id)
            ):
                if controller.active == enabled:
                    return False
                self.update_controller(kind, controller.object_id, active=enabled)
                return True

        raise ValueError("Instrument control was not found")

    def create_general(self, name: str = "General") -> RegisterGeneral:
        general = RegisterGeneral(
            general_id=_new_id(),
            name=_required_name(name),
            voice_states={voice_id: False for voice_id in self.state.voices},
            coupler_states={coupler.key: False for coupler in self.state.couplers},
        )
        self.state.generals.append(general)
        try:
            self._save_generals()
        except Exception:
            self.state.generals.remove(general)
            raise
        return general

    def rename_general(self, general_id: str, name: str) -> None:
        general = self._general(general_id)
        previous_name = general.name
        general.name = _required_name(name)
        try:
            self._save_generals()
        except Exception:
            general.name = previous_name
            raise

    def set_general_voice_state(
        self, general_id: str, voice_id: int, enabled: bool
    ) -> None:
        general = self._general(general_id)
        self._voice(voice_id)
        had_state = voice_id in general.voice_states
        previous = general.voice_states.get(voice_id, False)
        general.voice_states[voice_id] = bool(enabled)
        try:
            self._save_generals()
        except Exception:
            if had_state:
                general.voice_states[voice_id] = previous
            else:
                general.voice_states.pop(voice_id, None)
            raise

    def set_general_coupler_state(
        self,
        general_id: str,
        key: tuple[str, str, int],
        enabled: bool,
    ) -> None:
        general = self._general(general_id)
        if not any(coupler.key == key for coupler in self.state.couplers):
            raise ValueError("Coupler was not found")
        had_state = key in general.coupler_states
        previous = general.coupler_states.get(key, False)
        general.coupler_states[key] = bool(enabled)
        try:
            self._save_generals()
        except Exception:
            if had_state:
                general.coupler_states[key] = previous
            else:
                general.coupler_states.pop(key, None)
            raise

    def trigger_general(self, general_id: str) -> str | None:
        self.set_general_active(general_id, self.active_general_id != general_id)
        return self.active_general_id

    def set_general_active(self, general_id: str, enabled: bool) -> bool:
        if enabled:
            self._general(general_id)
            new_active_id = general_id
        else:
            new_active_id = (
                None if self.active_general_id == general_id
                else self.active_general_id
            )
        if new_active_id == self.active_general_id:
            return False
        self.active_general_id = new_active_id
        self._apply_active_general()
        return True

    def delete_general(self, general_id: str) -> None:
        general = self._general(general_id)
        index = self.state.generals.index(general)
        previous_active_id = self.active_general_id
        self.state.generals.pop(index)
        if previous_active_id == general_id:
            self.active_general_id = None
        self._apply_active_general()
        removed_assignments = {
            control_id: assignment
            for control_id, assignment in self.state.midi_assignments.items()
            if control_id == midi_control_id("general", general_id)
        }
        try:
            self._save_generals()
        except Exception:
            self.state.midi_assignments.update(removed_assignments)
            self.state.generals.insert(index, general)
            self.active_general_id = previous_active_id
            self._apply_active_general()
            raise

    def add_keyboard(
        self,
        name: str,
        keyboard_type: str,
        device_id: str,
        channel: int | None = None,
    ) -> OrganKeyboard:
        name = _required_name(name)
        if keyboard_type not in {"Manual", "Pedal"}:
            raise ValueError("Keyboard type must be Manual or Pedal")
        if len(self.state.keyboards) >= MAX_ORGAN_KEYBOARDS:
            raise ValueError(
                f"An organ can have at most {MAX_ORGAN_KEYBOARDS} keyboards"
            )
        if keyboard_type == "Pedal" and any(
            item.keyboard_type == "Pedal" for item in self.state.keyboards
        ):
            raise ValueError("Only one Pedal keyboard can exist")
        if channel is None:
            channel = self.suggested_channel(device_id)
        if (
            not isinstance(channel, int)
            or isinstance(channel, bool)
            or channel not in DEVICE_LOGICAL_CHANNELS
        ):
            raise ValueError(
                f"Logical channels {', '.join(map(str, sorted(RESERVED_LOGICAL_CHANNELS)))} "
                "are reserved"
            )
        self._validate_keyboard_device(device_id)
        self._validate_channel_assignment(device_id, channel)
        keyboard = OrganKeyboard(
            object_id=_new_id(),
            name=name,
            keyboard_type=keyboard_type,
            device_id=device_id,
            channel=channel,
            coupler_slot=next(
                slot
                for slot in range(MAX_ORGAN_KEYBOARDS)
                if slot
                not in {item.coupler_slot for item in self.state.keyboards}
            ),
        )
        self.state.keyboards.append(keyboard)
        self._regenerate_couplers()
        self.save()
        return keyboard

    def remove_keyboard(self, object_id: str) -> None:
        keyboard = self._keyboard(object_id)
        self.state.keyboards.remove(keyboard)
        self._remove_unreferenced_voices(keyboard.voice_ids or [])
        self.state.couplers = [
            item
            for item in self.state.couplers
            if item.source_id != object_id and item.destination_id != object_id
        ]
        self._regenerate_couplers()
        self.save()

    def rename_keyboard(self, object_id: str, name: str) -> None:
        self._keyboard(object_id).name = _required_name(name)
        self.save()

    def assign_keyboard(
        self, object_id: str, device_id: str, channel: int
    ) -> None:
        if (
            not isinstance(channel, int)
            or isinstance(channel, bool)
            or channel not in DEVICE_LOGICAL_CHANNELS
        ):
            raise ValueError(
                f"Logical channels {', '.join(map(str, sorted(RESERVED_LOGICAL_CHANNELS)))} "
                "are reserved"
            )
        self._validate_keyboard_device(device_id)
        self._validate_channel_assignment(device_id, channel, object_id)
        keyboard = self._keyboard(object_id)
        keyboard.device_id = device_id
        keyboard.channel = channel
        self.save()

    def suggested_channel(
        self, device_id: str, excluding_keyboard_id: str | None = None
    ) -> int:
        same_device = next(
            (
                item.channel
                for item in self.state.keyboards
                if item.device_id == device_id
                and item.object_id != excluding_keyboard_id
            ),
            None,
        )
        if same_device is not None:
            return same_device
        occupied = {
            item.channel
            for item in self.state.keyboards
            if item.object_id != excluding_keyboard_id
        }
        available = next(
            (
                channel
                for channel in DEVICE_LOGICAL_CHANNELS
                if channel not in occupied
            ),
            None,
        )
        if available is None:
            raise ValueError("All non-reserved logical MIDI channels are assigned")
        return available

    def set_coupler(
        self, source_id: str, destination_id: str, octave_shift: int, enabled: bool
    ) -> None:
        coupler = next(
            (
                item
                for item in self.state.couplers
                if item.key == (source_id, destination_id, octave_shift)
            ),
            None,
        )
        if coupler is None:
            raise ValueError("Coupler was not found")
        coupler.enabled = enabled
        self.save()

    def set_coupler_by_midi_note(self, note: int, enabled: bool) -> Coupler:
        if (
            not isinstance(note, int)
            or isinstance(note, bool)
            or not 0 <= note <= 127
        ):
            raise ValueError("Coupler MIDI note must be between 0 and 127")
        coupler = next(
            (item for item in self.state.couplers if item.midi_note == note),
            None,
        )
        if coupler is None:
            raise ValueError(f"Coupler MIDI note {note} was not found")
        self.set_coupler(
            coupler.source_id,
            coupler.destination_id,
            coupler.octave_shift,
            enabled,
        )
        return coupler

    def set_combination_states(
        self,
        voice_states: dict[int, bool],
        coupler_states: dict[tuple[str, str, int], bool],
    ) -> None:
        voices = {
            voice_id: self._voice(voice_id) for voice_id in voice_states
        }
        couplers_by_key = {
            coupler.key: coupler for coupler in self.state.couplers
        }
        couplers = {}
        for key in coupler_states:
            coupler = couplers_by_key.get(key)
            if coupler is None:
                raise ValueError("Coupler was not found")
            couplers[key] = coupler
        previous_voices = {
            voice_id: (voice.enabled, voice.crescendo_enabled)
            for voice_id, voice in voices.items()
        }
        previous_couplers = {
            key: (coupler.enabled, coupler.crescendo_enabled)
            for key, coupler in couplers.items()
        }
        for voice_id, enabled in voice_states.items():
            voice = voices[voice_id]
            voice.enabled = enabled
            voice.crescendo_enabled = False
        for key, enabled in coupler_states.items():
            coupler = couplers[key]
            coupler.enabled = enabled
            coupler.crescendo_enabled = False
        try:
            self.save()
        except Exception:
            for voice_id, (enabled, crescendo_enabled) in previous_voices.items():
                voice = voices[voice_id]
                voice.enabled = enabled
                voice.crescendo_enabled = crescendo_enabled
            for key, (enabled, crescendo_enabled) in previous_couplers.items():
                coupler = couplers[key]
                coupler.enabled = enabled
                coupler.crescendo_enabled = crescendo_enabled
            raise

    def save_combination(self, number: int) -> None:
        _validate_combination_number(number)
        previous = self.state.combination_presets.get(number)
        self.state.combination_presets[number] = CombinationPreset(
            voice_states={
                voice_id: voice.is_enabled
                for voice_id, voice in self.state.voices.items()
            },
            coupler_states={
                coupler.key: coupler.is_enabled
                for coupler in self.state.couplers
            },
        )
        try:
            self.save()
            self._save_combination_slots()
        except Exception:
            if previous is None:
                self.state.combination_presets.pop(number)
            else:
                self.state.combination_presets[number] = previous
            raise

    @property
    def profile_storage_errors(self) -> tuple[str, ...]:
        return tuple(self._profile_storage_errors)

    @property
    def crescendo_configurations(self) -> tuple[dict[str, str], ...]:
        return tuple(
            {"config_id": item["config_id"], "name": item["name"]}
            for item in self._crescendo_configs
        )

    @property
    def combination_configurations(self) -> tuple[dict[str, str], ...]:
        return tuple(
            {"config_id": item["config_id"], "name": item["name"]}
            for item in self._combination_configs
        )

    def list_profiles(self) -> list[dict[str, str]]:
        profiles = self.profile_store.list_profiles()
        errors = list(self.profile_store.last_errors)
        if self._startup_profile_error is not None:
            errors.insert(0, self._startup_profile_error)
        self._profile_storage_errors = list(dict.fromkeys(errors))
        return profiles

    def create_combination_config(self, name: str) -> str:
        if self.active_profile_id is None:
            raise ValueError("Create or load an instrument profile first")
        name = _required_name(name)
        self._validate_combination_config_name(name)
        config_id = uuid.uuid4().hex
        config = {
            "config_id": config_id,
            "name": name,
            "slots": self._combination_slot_records(),
        }
        configurations = [*self._combination_configs, config]
        self._persist_combination_config_data(configurations, config_id)
        self._combination_configs = configurations
        self.active_combination_id = config_id
        return config_id

    def save_combination_config(self) -> None:
        config = self._active_combination_config()
        configurations = [
            {
                **item,
                "slots": (
                    self._combination_slot_records()
                    if item["config_id"] == config["config_id"]
                    else item["slots"]
                ),
            }
            for item in self._combination_configs
        ]
        self._persist_combination_config_data(
            configurations, self.active_combination_id or ""
        )
        self._combination_configs = configurations

    def load_combination_config(self, config_id: str) -> None:
        if self.active_profile_id is None:
            raise ValueError("Create or load an instrument profile first")
        config = next(
            (
                item
                for item in self._combination_configs
                if item["config_id"] == config_id
            ),
            None,
        )
        if config is None:
            raise ValueError("Combination set was not found")
        presets = self._combination_presets_from_slots(config["slots"])
        self._validate_combination_presets(config["name"], presets)
        self.profile_store.save_combination_configs(
            self.active_profile_id, self._combination_configs, config_id
        )
        self.state.combination_presets = presets
        self.active_combination_id = config_id

    def rename_combination_config(self, config_id: str, name: str) -> None:
        name = _required_name(name)
        self._validate_combination_config_name(name, excluding_id=config_id)
        configurations = [
            {
                **item,
                "name": name if item["config_id"] == config_id else item["name"],
            }
            for item in self._combination_configs
        ]
        if len(configurations) == len(self._combination_configs) and not any(
            item["config_id"] == config_id for item in self._combination_configs
        ):
            raise ValueError("Combination set was not found")
        self._persist_combination_config_data(
            configurations, self.active_combination_id or ""
        )
        self._combination_configs = configurations

    def delete_combination_config(self, config_id: str) -> None:
        if self.active_profile_id is None:
            raise ValueError("Create or load an instrument profile first")
        if len(self._combination_configs) <= 1:
            raise ValueError("A profile must keep at least one combination set")
        configurations = [
            item
            for item in self._combination_configs
            if item["config_id"] != config_id
        ]
        if len(configurations) == len(self._combination_configs):
            raise ValueError("Combination set was not found")
        was_active = self.active_combination_id == config_id
        active_id = self.active_combination_id
        if was_active:
            active_id = configurations[0]["config_id"]
        self._persist_combination_config_data(configurations, active_id or "")
        self._combination_configs = configurations
        self.active_combination_id = active_id
        if was_active:
            self.state.combination_presets = self._combination_presets_from_slots(
                configurations[0]["slots"]
            )

    def _active_combination_config(self) -> dict[str, Any]:
        if self.active_profile_id is None or self.active_combination_id is None:
            raise ValueError("Create or load an instrument profile first")
        return next(
            item
            for item in self._combination_configs
            if item["config_id"] == self.active_combination_id
        )

    def _validate_combination_config_name(
        self, name: str, *, excluding_id: str | None = None
    ) -> None:
        if self.active_profile_id is None:
            raise ValueError("Create or load an instrument profile first")
        if any(
            item["config_id"] != excluding_id
            and item["name"].casefold() == name.casefold()
            for item in self._combination_configs
        ):
            raise ValueError(f"A combination set named '{name}' already exists")

    def create_profile(self, name: str) -> str:
        name = _required_name(name)
        self._sync_crescendo_routes()
        profile_id = uuid.uuid4().hex
        current_stages = self.state.to_dict()["crescendo_stages"]
        if self._crescendo_configs:
            config_id_mapping = {
                item["config_id"]: uuid.uuid4().hex
                for item in self._crescendo_configs
            }
            active_source_id = self.active_crescendo_id
            if active_source_id not in config_id_mapping:
                active_source_id = self._crescendo_configs[0]["config_id"]
            configs = [
                {
                    "config_id": config_id_mapping[item["config_id"]],
                    "name": item["name"],
                    "stages": copy.deepcopy(
                        current_stages
                        if item["config_id"] == active_source_id
                        else item["stages"]
                    ),
                }
                for item in self._crescendo_configs
            ]
            config_id = config_id_mapping[active_source_id]
        else:
            config_id = uuid.uuid4().hex
            configs = [
                {
                    "config_id": config_id,
                    "name": "Default",
                    "stages": current_stages,
                }
            ]
        if self._combination_configs:
            combination_id_mapping = {
                item["config_id"]: uuid.uuid4().hex
                for item in self._combination_configs
            }
            active_combination_source_id = self.active_combination_id
            if active_combination_source_id not in combination_id_mapping:
                active_combination_source_id = self._combination_configs[0][
                    "config_id"
                ]
            combination_configs = [
                {
                    "config_id": combination_id_mapping[item["config_id"]],
                    "name": item["name"],
                    "slots": copy.deepcopy(
                        self._combination_slot_records()
                        if item["config_id"] == active_combination_source_id
                        else item["slots"]
                    ),
                }
                for item in self._combination_configs
            ]
            active_combination_id = combination_id_mapping[
                active_combination_source_id
            ]
        else:
            active_combination_id = uuid.uuid4().hex
            combination_configs = [
                {
                    "config_id": active_combination_id,
                    "name": "Default",
                    "slots": self._combination_slot_records(),
                }
            ]
        self.profile_store.save_profile(
            profile_id,
            name,
            self.state.to_dict(),
            combination_configs,
            active_combination_id,
            configs,
            config_id,
            self._serialize_device_infos(),
        )
        self.active_profile_id = profile_id
        self.active_profile_name = name
        self._combination_configs = combination_configs
        self.active_combination_id = active_combination_id
        self._crescendo_configs = configs
        self.active_crescendo_id = config_id
        self.profile_store.set_last_used_profile(profile_id)
        return profile_id

    def create_empty_profile(self, name: str) -> str:
        name = _required_name(name)
        profile_id = uuid.uuid4().hex
        config_id = uuid.uuid4().hex
        empty_state = OrganState()
        configs = [
            {
                "config_id": config_id,
                "name": "Default",
                "stages": [],
            }
        ]
        combination_id = uuid.uuid4().hex
        combination_configs = [
            {
                "config_id": combination_id,
                "name": "Default",
                "slots": [
                    {
                        "number": number,
                        "voice_states": [],
                        "coupler_states": [],
                    }
                    for number in range(MAX_COMBINATIONS)
                ],
            }
        ]
        self.profile_store.save_profile(
            profile_id,
            name,
            empty_state.to_dict(),
            combination_configs,
            combination_id,
            configs,
            config_id,
            [],
        )
        try:
            self.profile_store.set_last_used_profile(profile_id)
        except Exception:
            self.profile_store.delete_profile(profile_id)
            raise

        self.state = empty_state
        self.active_general_id = None
        self.device_infos = {}
        self._combination_configs = combination_configs
        self.active_combination_id = combination_id
        self._crescendo_configs = configs
        self.active_profile_id = profile_id
        self.active_profile_name = name
        self.active_crescendo_id = config_id
        self._profile_storage_errors = []
        self._startup_profile_error = None
        return profile_id

    def save_profile(self) -> None:
        if self.active_profile_id is None or self.active_profile_name is None:
            raise ValueError("Create or load an instrument profile first")
        self._persist_active_profile()
        self.profile_store.set_last_used_profile(self.active_profile_id)

    def load_profile(self, profile_id: str) -> None:
        data = self.profile_store.load_profile(profile_id)
        state_data = dict(data["state"])
        slots = data["slots"]
        presets = self._combination_presets_from_slots(slots)
        config_data = data["crescendo_configs"]
        for config in config_data:
            OrganState.from_dict({"crescendo_stages": config["stages"]})
        active_config = next(
            item
            for item in config_data
            if item["config_id"] == data["active_crescendo_id"]
        )
        state_data.pop("combination_presets", None)
        state_data["crescendo_stages"] = active_config["stages"]
        loaded_state = OrganState.from_dict(state_data)
        loaded_state.combination_presets = presets
        known_voice_ids = set(loaded_state.voices)
        known_coupler_keys = {item.key for item in loaded_state.couplers}
        for number, preset in loaded_state.combination_presets.items():
            if not set(preset.voice_states) <= known_voice_ids:
                raise ValueError(
                    f"Combination {number} references an unknown voice"
                )
            if not set(preset.coupler_states) <= known_coupler_keys:
                raise ValueError(
                    f"Combination {number} references an unknown coupler"
                )
        for config in data["combination_configs"]:
            config_presets = self._combination_presets_from_slots(config["slots"])
            if any(
                not set(preset.voice_states) <= known_voice_ids
                or not set(preset.coupler_states) <= known_coupler_keys
                for preset in config_presets.values()
            ):
                raise ValueError(
                    f"Combination set '{config['name']}' references an unknown voice or coupler"
                )
        for config in config_data:
            config_state = OrganState.from_dict(
                {"crescendo_stages": config["stages"]}
            )
            for stage in config_state.crescendo_stages:
                if not set(stage.voice_actions) <= known_voice_ids:
                    raise ValueError(
                        f"Crescendo configuration '{config['name']}' "
                        "references an unknown voice"
                    )
                if not set(stage.coupler_actions) <= known_coupler_keys:
                    raise ValueError(
                        f"Crescendo configuration '{config['name']}' "
                        "references an unknown coupler"
                    )
        loaded_device_infos = self._read_device_infos(data["midi_devices"])
        self.profile_store.set_last_used_profile(profile_id)

        self.state = loaded_state
        self.active_general_id = None
        self.device_infos = loaded_device_infos
        self._regenerate_couplers()
        self._sync_crescendo_routes()
        self._combination_configs = data["combination_configs"]
        self.active_combination_id = data["active_combination_id"]
        self._crescendo_configs = config_data
        self.active_profile_id = data["profile_id"]
        self.active_profile_name = data["name"]
        self.active_crescendo_id = data["active_crescendo_id"]
        self._profile_storage_errors = []
        self._startup_profile_error = None

    def rename_profile(self, profile_id: str, name: str) -> None:
        name = _required_name(name)
        data = self.profile_store.load_profile(profile_id)
        self.profile_store.save_profile(
            profile_id,
            name,
            data["state"],
            data["combination_configs"],
            data["active_combination_id"],
            data["crescendo_configs"],
            data["active_crescendo_id"],
            data["midi_devices"],
        )
        if profile_id == self.active_profile_id:
            self.active_profile_name = name

    def delete_profile(self, profile_id: str) -> None:
        self.profile_store.delete_profile(profile_id)
        if profile_id == self.active_profile_id:
            self.active_profile_id = None
            self.active_profile_name = None
            self.active_crescendo_id = None
            self._crescendo_configs = []
            self._combination_configs = []
            self.active_combination_id = None

    def create_crescendo_config(self, name: str) -> str:
        if self.active_profile_id is None:
            raise ValueError("Create or load an instrument profile first")
        name = _required_name(name)
        self._validate_crescendo_config_name(name)
        config_id = uuid.uuid4().hex
        config = {
            "config_id": config_id,
            "name": name,
            "stages": self.state.to_dict()["crescendo_stages"],
        }
        configurations = [*self._crescendo_configs, config]
        self.profile_store.save_crescendo_configs(
            self.active_profile_id, configurations, config_id
        )
        self._crescendo_configs = configurations
        self.active_crescendo_id = config_id
        return config_id

    def save_crescendo_config(self) -> None:
        config = self._active_crescendo_config()
        configurations = [
            {
                **item,
                "stages": (
                    self.state.to_dict()["crescendo_stages"]
                    if item["config_id"] == config["config_id"]
                    else item["stages"]
                ),
            }
            for item in self._crescendo_configs
        ]
        self._persist_crescendo_config_data(configurations)
        self._crescendo_configs = configurations

    def load_crescendo_config(self, config_id: str) -> None:
        if self.active_profile_id is None:
            raise ValueError("Create or load an instrument profile first")
        config = next(
            (
                item
                for item in self._crescendo_configs
                if item["config_id"] == config_id
            ),
            None,
        )
        if config is None:
            raise ValueError("Crescendo configuration was not found")
        updated_state = self.state.to_dict()
        updated_state["crescendo_stages"] = config["stages"]
        loaded_state = OrganState.from_dict(updated_state)
        self.profile_store.save_crescendo_configs(
            self.active_profile_id,
            self._crescendo_configs,
            config_id,
        )
        self.state = loaded_state
        self.active_crescendo_id = config_id
        self._apply_current_crescendo_value()
        self.save()

    def rename_crescendo_config(self, config_id: str, name: str) -> None:
        if self.active_profile_id is None:
            raise ValueError("Create or load an instrument profile first")
        name = _required_name(name)
        self._validate_crescendo_config_name(name, excluding_id=config_id)
        data = self.profile_store.load_profile(self.active_profile_id)
        configs = data["crescendo_configs"]
        config = next(
            (item for item in configs if item["config_id"] == config_id),
            None,
        )
        if config is None:
            raise ValueError("Crescendo configuration was not found")
        config["name"] = name
        self.profile_store.save_profile(
            data["profile_id"],
            data["name"],
            data["state"],
            data["combination_configs"],
            data["active_combination_id"],
            configs,
            data["active_crescendo_id"],
            data["midi_devices"],
        )
        active_config = next(
            item for item in self._crescendo_configs if item["config_id"] == config_id
        )
        active_config["name"] = name

    def delete_crescendo_config(self, config_id: str) -> None:
        if self.active_profile_id is None:
            raise ValueError("Create or load an instrument profile first")
        if len(self._crescendo_configs) <= 1:
            raise ValueError("A profile must keep at least one Crescendo configuration")
        data = self.profile_store.load_profile(self.active_profile_id)
        configs = [
            item
            for item in data["crescendo_configs"]
            if item["config_id"] != config_id
        ]
        if len(configs) == len(data["crescendo_configs"]):
            raise ValueError("Crescendo configuration was not found")
        was_active = self.active_crescendo_id == config_id
        active_id = data["active_crescendo_id"]
        if active_id == config_id:
            active_id = configs[0]["config_id"]
        self.profile_store.save_profile(
            data["profile_id"],
            data["name"],
            data["state"],
            data["combination_configs"],
            data["active_combination_id"],
            configs,
            active_id,
            data["midi_devices"],
        )
        self._crescendo_configs = configs
        self.active_crescendo_id = active_id
        if was_active:
            selected = next(item for item in configs if item["config_id"] == active_id)
            updated_state = self.state.to_dict()
            updated_state["crescendo_stages"] = selected["stages"]
            self.state = OrganState.from_dict(updated_state)
            self._apply_current_crescendo_value()
            self.save()

    def _active_crescendo_config(self) -> dict[str, Any]:
        if self.active_profile_id is None or self.active_crescendo_id is None:
            raise ValueError("Create or load an instrument profile first")
        return next(
            item
            for item in self._crescendo_configs
            if item["config_id"] == self.active_crescendo_id
        )

    def _validate_crescendo_config_name(
        self, name: str, *, excluding_id: str | None = None
    ) -> None:
        if self.active_profile_id is None:
            raise ValueError("Create or load an instrument profile first")
        if any(
            item["config_id"] != excluding_id
            and item["name"].casefold() == name.casefold()
            for item in self._crescendo_configs
        ):
            raise ValueError(
                f"A Crescendo configuration named '{name}' already exists"
            )

    def _apply_current_crescendo_value(self) -> None:
        for voice in self.state.voices.values():
            voice.crescendo_enabled = False
        for coupler in self.state.couplers:
            coupler.crescendo_enabled = False
        controller = self.state.crescendo
        if controller is not None and controller.active:
            self._apply_crescendo_transition(-1, controller.value)

    def _persist_crescendo_config_data(
        self, configurations: list[dict[str, Any]]
    ) -> None:
        if self.active_profile_id is None:
            raise ValueError("Create or load an instrument profile first")
        self.profile_store.save_crescendo_configs(
            self.active_profile_id,
            configurations,
            self.active_crescendo_id or "",
        )

    def _persist_active_profile(self) -> None:
        if self.active_profile_id is None or self.active_profile_name is None:
            raise ValueError("Create or load an instrument profile first")
        self._sync_crescendo_routes()
        state_data = self.state.to_dict()
        crescendo_configs = [
            {
                **item,
                "stages": (
                    state_data["crescendo_stages"]
                    if item["config_id"] == self.active_crescendo_id
                    else item["stages"]
                ),
            }
            for item in self._crescendo_configs
        ]
        combination_configs = [
            {
                **item,
                "slots": (
                    self._combination_slot_records()
                    if item["config_id"] == self.active_combination_id
                    else item["slots"]
                ),
            }
            for item in self._combination_configs
        ]
        self.profile_store.save_profile(
            self.active_profile_id,
            self.active_profile_name,
            state_data,
            combination_configs,
            self.active_combination_id or "",
            crescendo_configs,
            self.active_crescendo_id or "",
            self._serialize_device_infos(),
        )

    def _save_generals(self) -> None:
        self.save()
        if self.active_profile_id is not None:
            self._persist_active_profile()

    def _save_combination_slots(self) -> None:
        if self.active_profile_id is None or self.active_combination_id is None:
            return
        configurations = [
            {
                **item,
                "slots": (
                    self._combination_slot_records()
                    if item["config_id"] == self.active_combination_id
                    else item["slots"]
                ),
            }
            for item in self._combination_configs
        ]
        self._persist_combination_config_data(
            configurations, self.active_combination_id
        )
        self._combination_configs = configurations

    def _persist_combination_config_data(
        self, configurations: list[dict[str, Any]], active_id: str
    ) -> None:
        if self.active_profile_id is None:
            raise ValueError("Create or load an instrument profile first")
        self.profile_store.save_combination_configs(
            self.active_profile_id, configurations, active_id
        )

    def _combination_presets_from_slots(
        self, slots: list[dict[str, Any]]
    ) -> dict[int, CombinationPreset]:
        presets: dict[int, CombinationPreset] = {}
        for slot in slots:
            voice_states = {
                item["voice_id"]: item["state"]
                for item in slot["voice_states"]
            }
            coupler_states = {
                (
                    item["source_id"],
                    item["destination_id"],
                    item["octave_shift"],
                ): item["state"]
                for item in slot["coupler_states"]
            }
            if voice_states or coupler_states:
                presets[slot["number"]] = CombinationPreset(
                    voice_states, coupler_states
                )
        return presets

    def _validate_combination_presets(
        self, name: str, presets: dict[int, CombinationPreset]
    ) -> None:
        known_voice_ids = set(self.state.voices)
        known_coupler_keys = {item.key for item in self.state.couplers}
        for number, preset in presets.items():
            if not set(preset.voice_states) <= known_voice_ids:
                raise ValueError(
                    f"Combination set '{name}', slot {number} references an unknown voice"
                )
            if not set(preset.coupler_states) <= known_coupler_keys:
                raise ValueError(
                    f"Combination set '{name}', slot {number} references an unknown coupler"
                )

    def _combination_slot_records(self) -> list[dict[str, Any]]:
        presets = self.state.combination_presets
        slots = []
        for number in range(MAX_COMBINATIONS):
            preset = presets.get(number)
            slots.append(
                {
                    "number": number,
                    "voice_states": (
                        [
                            {"voice_id": voice_id, "state": state}
                            for voice_id, state in sorted(
                                preset.voice_states.items()
                            )
                        ]
                        if preset is not None
                        else []
                    ),
                    "coupler_states": (
                        [
                            {
                                "source_id": key[0],
                                "destination_id": key[1],
                                "octave_shift": key[2],
                                "state": state,
                            }
                            for key, state in sorted(preset.coupler_states.items())
                        ]
                        if preset is not None
                        else []
                    ),
                }
            )
        return slots

    def _serialize_device_infos(self) -> list[dict[str, Any]]:
        return [
            {
                "device_id": item.device_id,
                "name": item.name,
                "input_name": item.input_name,
                "output_name": item.output_name,
                "input_id": item.input_id,
                "output_id": item.output_id,
                "legacy_port_name": item.legacy_port_name,
            }
            for item in self.device_infos.values()
        ]

    def combination_states(
        self, number: int
    ) -> CombinationPreset:
        _validate_combination_number(number)
        preset = self.state.combination_presets.get(number)
        return CombinationPreset(
            voice_states={
                voice_id: (
                    preset.voice_states.get(voice_id, False)
                    if preset is not None
                    else False
                )
                for voice_id in self.state.voices
            },
            coupler_states={
                coupler.key: (
                    preset.coupler_states.get(coupler.key, False)
                    if preset is not None
                    else False
                )
                for coupler in self.state.couplers
            },
        )

    def set_selected_combination(self, number: int) -> None:
        _validate_combination_number(number)
        if self.state.selected_combination == number:
            return
        previous = self.state.selected_combination
        self.state.selected_combination = number
        try:
            self.save()
        except Exception:
            self.state.selected_combination = previous
            raise

    def add_crescendo_stage(self) -> CrescendoStage:
        if len(self.state.crescendo_stages) >= MAX_CRESCENDO_STAGES:
            raise ValueError(
                f"Crescendo supports a maximum of {MAX_CRESCENDO_STAGES} stages"
            )
        stage = CrescendoStage(
            stage_id=_new_id(),
            voice_actions={voice_id: False for voice_id in self.state.voices},
            coupler_actions={
                coupler.key: False for coupler in self.state.couplers
            },
        )
        self.state.crescendo_stages.append(stage)
        self.save()
        return stage

    def remove_crescendo_stage(self, stage_id: str) -> None:
        stage = next(
            (
                item
                for item in self.state.crescendo_stages
                if item.stage_id == stage_id
            ),
            None,
        )
        if stage is None:
            raise ValueError("Crescendo stage was not found")
        self.state.crescendo_stages.remove(stage)
        self.save()

    def set_crescendo_route(
        self,
        stage_id: str,
        route_kind: str,
        route_id: int | tuple[str, str, int],
        route_state: bool,
    ) -> None:
        if not isinstance(route_state, bool):
            raise ValueError("Crescendo routing state must be true or false")
        stage = next(
            (
                item
                for item in self.state.crescendo_stages
                if item.stage_id == stage_id
            ),
            None,
        )
        if stage is None:
            raise ValueError("Crescendo stage was not found")

        if route_kind == "voice":
            if not isinstance(route_id, int) or isinstance(route_id, bool):
                raise ValueError("Invalid Crescendo voice identifier")
            if route_id not in self.state.voices:
                raise ValueError(f"Voice ID {route_id} was not found")
            stage.voice_actions[route_id] = route_state
        elif route_kind == "coupler":
            if (
                not isinstance(route_id, tuple)
                or len(route_id) != 3
                or not isinstance(route_id[0], str)
                or not isinstance(route_id[1], str)
                or not isinstance(route_id[2], int)
                or isinstance(route_id[2], bool)
            ):
                raise ValueError("Invalid Crescendo coupler identifier")
            coupler = next(
                (item for item in self.state.couplers if item.key == route_id),
                None,
            )
            if coupler is None:
                raise ValueError("Coupler was not found")
            stage.coupler_actions[coupler.key] = route_state
        else:
            raise ValueError(f"Unknown Crescendo route type: {route_kind}")
        self.save()

    def add_controller(
        self,
        kind: str,
        name: str,
        device_id: str,
        cc: int = 11,
    ) -> ControllerObject:
        name = _required_name(name)
        if kind != "Combinations" and not 0 <= cc <= 127:
            raise ValueError("MIDI CC must be between 0 and 127")
        if kind == "Combinations":
            self._validate_combinations_device(device_id)
            if self.state.combinations is not None:
                raise ValueError("Only one Combinations object can exist")
            controller = ControllerObject(_new_id(), name, device_id, cc)
            self.state.combinations = controller
        elif kind == "Crescendo":
            if self.state.crescendo is not None:
                raise ValueError("Only one Crescendo object can exist")
            controller = ControllerObject(_new_id(), name, device_id, cc)
            self.state.crescendo = controller
        elif kind == "Swell":
            controller = ControllerObject(_new_id(), name, device_id, cc)
            self.state.swells.append(controller)
        else:
            raise ValueError(f"Unknown controller type: {kind}")
        self.save()
        return controller

    def add_general_swell(
        self, name: str, device_id: str, cc: int = 11
    ) -> GeneralSwellObject:
        name = _required_name(name)
        if not 0 <= cc <= 127:
            raise ValueError("MIDI CC must be between 0 and 127")
        item = GeneralSwellObject(_new_id(), name, device_id, cc)
        self.state.general_swells.append(item)
        self.save()
        return item

    def remove_controller(self, kind: str, object_id: str) -> None:
        if kind == "Combinations":
            if self.state.combinations and self.state.combinations.object_id == object_id:
                self.state.combinations = None
        elif kind == "Crescendo":
            if self.state.crescendo and self.state.crescendo.object_id == object_id:
                self.state.crescendo = None
        elif kind == "Swell":
            self.state.swells = [
                item for item in self.state.swells if item.object_id != object_id
            ]
            for general in self.state.general_swells:
                general.swell_ids = [
                    swell_id for swell_id in general.swell_ids if swell_id != object_id
                ]
        elif kind == "General Swell":
            self.state.general_swells = [
                item
                for item in self.state.general_swells
                if item.object_id != object_id
            ]
        else:
            raise ValueError(f"Unknown controller type: {kind}")
        self.save()

    def update_controller(
        self,
        kind: str,
        object_id: str,
        *,
        name: str | None = None,
        device_id: str | None = None,
        cc: int | None = None,
        value: int | None = None,
        active: bool | None = None,
        inverted: bool | None = None,
    ) -> None:
        if kind == "Combinations" and cc is not None:
            raise ValueError("Combinations use MIDI notes, not CCs")
        controller = self._controller(kind, object_id)
        if device_id is not None:
            if kind == "Combinations":
                self._validate_combinations_device(device_id)
        if name is not None:
            controller.name = _required_name(name)
        if device_id is not None:
            controller.device_id = device_id
        if cc is not None:
            if not 0 <= cc <= 127:
                raise ValueError("MIDI CC must be between 0 and 127")
            controller.cc = cc
        if value is not None:
            if not 0 <= value <= 127:
                raise ValueError("MIDI value must be between 0 and 127")
            controller.value = value
        if active is not None:
            controller.active = bool(active)
        if inverted is not None:
            controller.inverted = bool(inverted)
        self.save()

    def assign_general_swell(
        self, object_id: str, swell_id: str, assigned: bool
    ) -> None:
        general = next(
            item
            for item in self.state.general_swells
            if item.object_id == object_id
        )
        if not any(item.object_id == swell_id for item in self.state.swells):
            raise ValueError("Swell object was not found")
        if assigned and swell_id not in general.swell_ids:
            general.swell_ids.append(swell_id)
        elif not assigned and swell_id in general.swell_ids:
            general.swell_ids.remove(swell_id)
        self.save()

    def add_voice(self, keyboard_id: str, name: str) -> Voice:
        with self._voice_lock:
            keyboard = self._keyboard(keyboard_id)
            voice_id = next(
                (value for value in range(256) if value not in self.state.voices),
                None,
            )
            if voice_id is None:
                raise ValueError("All 256 voice IDs are in use")
            voice = Voice(voice_id, _required_name(name))
            self.state.voices[voice_id] = voice
            if keyboard.voice_ids is None:
                keyboard.voice_ids = []
            keyboard.voice_ids.append(voice_id)
            self._sync_general_routes()
            self.save()
            return voice

    def enable_voices(self, keyboard_id: str) -> None:
        keyboard = self._keyboard(keyboard_id)
        if keyboard.voice_ids is None:
            keyboard.voice_ids = []
            self.save()

    def voices_for_keyboard(self, keyboard_id: str) -> list[Voice]:
        keyboard = self._keyboard(keyboard_id)
        return [
            self.state.voices[voice_id]
            for voice_id in keyboard.voice_ids or []
            if voice_id in self.state.voices
        ]

    def assign_voice(self, keyboard_id: str, voice_id: int) -> None:
        keyboard = self._keyboard(keyboard_id)
        if voice_id not in self.state.voices:
            raise ValueError(f"Voice ID {voice_id} was not found")
        if keyboard.voice_ids is None:
            keyboard.voice_ids = []
        if voice_id not in keyboard.voice_ids:
            keyboard.voice_ids.append(voice_id)
            self.save()

    def remove_voice(self, keyboard_id: str, voice_id: int) -> None:
        keyboard = self._keyboard(keyboard_id)
        if keyboard.voice_ids is not None and voice_id in keyboard.voice_ids:
            keyboard.voice_ids.remove(voice_id)
            self._remove_unreferenced_voices([voice_id])
            self.save()

    def remove_voices(self, keyboard_id: str) -> None:
        keyboard = self._keyboard(keyboard_id)
        removed = keyboard.voice_ids or []
        keyboard.voice_ids = None
        self._remove_unreferenced_voices(removed)
        self.save()

    def update_voice(
        self,
        voice_id: int,
        *,
        name: str | None = None,
    ) -> None:
        voice = self._voice(voice_id)
        if name is not None:
            voice.name = _required_name(name)
        self.save()

    def set_voice_enabled(self, voice_id: int, enabled: bool) -> bool:
        voice = self._voice(voice_id)
        enabled = bool(enabled)
        if voice.enabled == enabled:
            return False
        voice.enabled = enabled
        self.save()
        return True

    def set_value(self, kind: str, object_id: str, value: int) -> list[ControllerObject]:
        if not 0 <= value <= 127:
            raise ValueError("MIDI value must be between 0 and 127")
        controller = self._controller(kind, object_id)
        previous_value = controller.value
        controller.value = value
        changed = [controller]
        if kind == "Crescendo" and controller.active:
            self._apply_crescendo_transition(previous_value, value)
        if kind == "General Swell" and isinstance(controller, GeneralSwellObject):
            for swell_id in controller.swell_ids:
                swell = self._controller("Swell", swell_id)
                if swell.value != value:
                    swell.value = value
                    changed.append(swell)
        elif kind == "Swell":
            for general in self.state.general_swells:
                if object_id in general.swell_ids and general.value != value:
                    general.value = value
                    changed.append(general)
        self.save()
        return changed

    def update_from_midi(self, device_id: str, message: list[int]) -> list[ControllerObject]:
        if len(message) < 3:
            return []
        status = message[0] & 0xF0
        if status == 0xB0:
            cc, midi_value = message[1], message[2]
            matches = [
                (kind, item)
                for kind, items in (
                    ("Crescendo", [self.state.crescendo] if self.state.crescendo else []),
                    ("Swell", self.state.swells),
                    ("General Swell", self.state.general_swells),
                )
                for item in items
                if item.device_id == device_id and item.cc == cc
            ]
            changed = []
            for kind, item in matches:
                value = 127 - midi_value if item.inverted else midi_value
                if item.value != value:
                    changed.extend(self.set_value(kind, item.object_id, value))
            return changed

        return []

    def set_device_infos(self, device_infos: list[MidiDeviceInfo]) -> None:
        self.device_infos = {item.device_id: item for item in device_infos}
        self.save()

    def _prune_midi_assignments(self) -> None:
        valid = self.midi_control_ids()
        for control_id in list(self.state.midi_assignments):
            if control_id not in valid:
                del self.state.midi_assignments[control_id]

    def save(self) -> None:
        self._prune_midi_assignments()
        self._sync_crescendo_routes()
        self._store.save(
            {
                "version": 1,
                "devices": {},
                "routes": [],
                "organizer": self.state.to_dict(),
                "midi_devices": [
                    {
                        "device_id": item.device_id,
                        "name": item.name,
                        "input_name": item.input_name,
                        "output_name": item.output_name,
                        "input_id": item.input_id,
                        "output_id": item.output_id,
                        "legacy_port_name": item.legacy_port_name,
                    }
                    for item in self.device_infos.values()
                ],
            }
        )

    def export_configuration(self, path: str | Path) -> None:
        self._sync_crescendo_routes()
        ConfigStore(path).save(
            {
                "version": 1,
                "devices": {},
                "routes": [],
                "organizer": self.state.to_dict(),
                "midi_devices": [
                    {
                        "device_id": item.device_id,
                        "name": item.name,
                        "input_name": item.input_name,
                        "output_name": item.output_name,
                        "input_id": item.input_id,
                        "output_id": item.output_id,
                        "legacy_port_name": item.legacy_port_name,
                    }
                    for item in self.device_infos.values()
                ],
            }
        )

    def import_configuration(self, path: str | Path) -> None:
        data = ConfigStore(path).load()
        organizer = data.get("organizer", {})
        if not isinstance(organizer, dict):
            raise ValueError("Organizer configuration must be a JSON object")
        self.state = OrganState.from_dict(organizer) if organizer else OrganState()
        self.active_general_id = None
        self.device_infos = self._read_device_infos(data.get("midi_devices", []))
        self._regenerate_couplers()
        self.save()

    def _controller(self, kind: str, object_id: str) -> ControllerObject:
        if kind == "Combinations":
            candidates = [self.state.combinations] if self.state.combinations else []
        elif kind == "Crescendo":
            candidates = [self.state.crescendo] if self.state.crescendo else []
        elif kind == "Swell":
            candidates = self.state.swells
        elif kind == "General Swell":
            candidates = self.state.general_swells
        else:
            raise ValueError(f"Unknown controller type: {kind}")
        return next(item for item in candidates if item.object_id == object_id)

    def _keyboard(self, object_id: str) -> OrganKeyboard:
        return next(
            item for item in self.state.keyboards if item.object_id == object_id
        )

    def _voice(self, voice_id: int) -> Voice:
        try:
            return self.state.voices[voice_id]
        except KeyError as exc:
            raise ValueError(f"Voice ID {voice_id} was not found") from exc

    def _general(self, general_id: str) -> RegisterGeneral:
        general = next(
            (item for item in self.state.generals if item.general_id == general_id),
            None,
        )
        if general is None:
            raise ValueError("General was not found")
        return general

    def midi_control_ids(self) -> set[str]:
        control_ids = {
            midi_control_id("voice", voice_id)
            for voice_id in self.state.voices
        }
        control_ids.update(
            midi_control_id("coupler", *coupler.key)
            for coupler in self.state.couplers
        )
        control_ids.update(
            midi_control_id("general", general.general_id)
            for general in self.state.generals
        )
        control_ids.update(
            midi_control_id("controller-active", kind, controller.object_id)
            for kind, controller in (
                [("Crescendo", self.state.crescendo)]
                + [("Swell", item) for item in self.state.swells]
                + [("General Swell", item) for item in self.state.general_swells]
            )
            if controller is not None
        )
        control_ids.update(combination_controls())
        return control_ids

    def midi_control_states(self) -> dict[str, bool]:
        states = {
            midi_control_id("voice", voice_id): voice.enabled
            for voice_id, voice in self.state.voices.items()
        }
        states.update(
            (midi_control_id("coupler", *coupler.key), coupler.enabled)
            for coupler in self.state.couplers
        )
        states.update(
            (
                midi_control_id("general", general.general_id),
                general.general_id == self.active_general_id,
            )
            for general in self.state.generals
        )
        states.update(
            (
                midi_control_id("controller-active", kind, controller.object_id),
                controller.active,
            )
            for kind, controller in (
                [("Crescendo", self.state.crescendo)]
                + [("Swell", item) for item in self.state.swells]
                + [("General Swell", item) for item in self.state.general_swells]
            )
            if controller is not None
        )
        return states

    def _apply_active_general(self) -> None:
        active = (
            self._general(self.active_general_id)
            if self.active_general_id is not None
            else None
        )
        for voice_id, voice in self.state.voices.items():
            voice.general_enabled = (
                active.voice_states.get(voice_id, False)
                if active is not None
                else None
            )
        for coupler in self.state.couplers:
            coupler.general_enabled = (
                active.coupler_states.get(coupler.key, False)
                if active is not None
                else None
            )

    def _sync_general_routes(self) -> None:
        voice_ids = set(self.state.voices)
        coupler_keys = {coupler.key for coupler in self.state.couplers}
        for general in self.state.generals:
            general.voice_states = {
                voice_id: general.voice_states.get(voice_id, False)
                for voice_id in voice_ids
            }
            general.coupler_states = {
                key: general.coupler_states.get(key, False)
                for key in coupler_keys
            }
        self._apply_active_general()

    def _remove_unreferenced_voices(self, voice_ids: list[int]) -> None:
        referenced = {
            voice_id
            for keyboard in self.state.keyboards
            for voice_id in keyboard.voice_ids or []
        }
        for voice_id in voice_ids:
            if voice_id not in referenced:
                self.state.voices.pop(voice_id, None)
                for preset in self.state.combination_presets.values():
                    preset.voice_states.pop(voice_id, None)
        self._sync_general_routes()

    def _validate_keyboard_device(self, device_id: str) -> None:
        combination = self.state.combinations
        if combination is not None and combination.device_id == device_id:
            raise ValueError(
                "A keyboard cannot share a MIDI endpoint with the Combinations device"
            )

    def _validate_combinations_device(self, device_id: str) -> None:
        assigned_devices = {
            keyboard.device_id for keyboard in self.state.keyboards
        }
        if device_id in assigned_devices:
            raise ValueError(
                "The Combinations device cannot share a MIDI endpoint with "
                "keyboards"
            )

    def _validate_channel_assignment(
        self,
        device_id: str,
        channel: int,
        excluding_keyboard_id: str | None = None,
    ) -> None:
        for keyboard in self.state.keyboards:
            if keyboard.object_id == excluding_keyboard_id:
                continue
            if keyboard.device_id == device_id and keyboard.channel != channel:
                raise ValueError(
                    "Keyboards assigned to the same MIDI device must share a channel"
                )
            if keyboard.device_id != device_id and keyboard.channel == channel:
                raise ValueError(f"Logical channel {channel} is already assigned")

    def _regenerate_couplers(self) -> None:
        existing = {
            item.key: (
                item.enabled,
                item.crescendo_enabled,
                item.general_enabled,
            )
            for item in self.state.couplers
        }
        couplers = []
        for destination in self.state.keyboards:
            for source in self.state.keyboards:
                for shift in (0, 12, -12):
                    enabled, crescendo_enabled, general_enabled = existing.get(
                        (source.object_id, destination.object_id, shift),
                        (False, False, None),
                    )
                    couplers.append(
                        Coupler(
                            source_id=source.object_id,
                            destination_id=destination.object_id,
                            octave_shift=shift,
                            enabled=enabled,
                            crescendo_enabled=crescendo_enabled,
                            source_slot=source.coupler_slot,
                            destination_slot=destination.coupler_slot,
                            general_enabled=general_enabled,
                        )
                    )
        self.state.couplers = couplers
        self._sync_general_routes()

    def _sync_crescendo_routes(self) -> None:
        voice_ids = set(self.state.voices)
        coupler_keys = {item.key for item in self.state.couplers}
        for stage in self.state.crescendo_stages:
            stage.voice_actions = {
                voice_id: stage.voice_actions.get(voice_id, False)
                for voice_id in voice_ids
            }
            stage.coupler_actions = {
                key: stage.coupler_actions.get(key, False)
                for key in coupler_keys
            }

    def _apply_crescendo_transition(
        self, previous_value: int, value: int
    ) -> None:
        if previous_value < value:
            stage_indices = range(previous_value + 1, value + 1)
        else:
            stage_indices = range(previous_value - 1, value - 1, -1)
        for stage_index in stage_indices:
            if stage_index >= len(self.state.crescendo_stages):
                continue
            stage = self.state.crescendo_stages[stage_index]
            for voice_id, action in stage.voice_actions.items():
                voice = self.state.voices.get(voice_id)
                if voice is not None:
                    voice.crescendo_enabled = action
            for coupler in self.state.couplers:
                action = stage.coupler_actions.get(coupler.key)
                coupler.crescendo_enabled = action

    @staticmethod
    def _read_device_infos(value: Any) -> dict[str, MidiDeviceInfo]:
        if not isinstance(value, list):
            raise ValueError("MIDI device configuration must be a list")
        devices = {}
        for item in value:
            if not isinstance(item, dict):
                raise ValueError("Invalid MIDI device configuration")
            input_name = _optional_string(item.get("input_name"))
            output_name = _optional_string(item.get("output_name"))
            if input_name is None and isinstance(item.get("input_port"), str):
                input_name = item["input_port"]
            if output_name is None and isinstance(item.get("output_port"), str):
                output_name = item["output_port"]
            legacy_value = item.get(
                "legacy_port_name",
                item.get("port_name", item.get("port_id", item.get("port"))),
            )
            legacy_port_name = (
                legacy_value if isinstance(legacy_value, str) else None
            )
            direction = item.get("direction")
            if legacy_port_name is not None:
                if direction == "input" and input_name is None:
                    input_name = legacy_port_name
                elif direction == "output" and output_name is None:
                    output_name = legacy_port_name
            if (
                legacy_port_name is not None
                and input_name is None
                and output_name is None
            ):
                logger.warning(
                    "Legacy MIDI endpoint '%s' has no direction; leaving it "
                    "unassigned until an input or output is selected.",
                    legacy_port_name,
                )
            elif (
                input_name is None
                and output_name is None
                and any(
                    isinstance(item.get(key), int)
                    and not isinstance(item.get(key), bool)
                    for key in ("input_port", "output_port", "port")
                )
            ):
                logger.warning(
                    "Legacy MIDI device '%s' stores runtime port indices only; "
                    "the endpoint assignments were left unconfigured.",
                    item.get("name", item.get("device_id", "unknown")),
                )
            info = MidiDeviceInfo(
                device_id=_string(item, "device_id"),
                name=_string(item, "name"),
                input_name=input_name,
                output_name=output_name,
                input_port=None,
                output_port=None,
                input_id=_optional_string(item.get("input_id"))
                or _stable_endpoint_id("input", input_name),
                output_id=_optional_string(item.get("output_id"))
                or _stable_endpoint_id("output", output_name),
                legacy_port_name=legacy_port_name,
            )
            devices[info.device_id] = info
        return devices


def _new_id() -> str:
    return str(uuid.uuid4())


def _stable_endpoint_id(direction: str, name: str | None) -> str | None:
    return f"rtmidi:{direction}:{name}" if name is not None else None


def _validate_combination_number(number: int) -> None:
    if (
        not isinstance(number, int)
        or isinstance(number, bool)
        or not 0 <= number < MAX_COMBINATIONS
    ):
        raise ValueError(
            f"Combination number must be between 0 and {MAX_COMBINATIONS - 1}"
        )


def _required_name(name: str) -> str:
    name = name.strip()
    if not name:
        raise ValueError("An object name is required")
    return name


def _string(data: dict[str, Any], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str):
        raise ValueError(f"Invalid {key}")
    return value


def _optional_string(value: Any) -> str | None:
    if value is not None and not isinstance(value, str):
        raise ValueError("Invalid MIDI port name")
    return value


def _device_scopes_overlap(
    first: list[str] | None, second: list[str] | None
) -> bool:
    return first is None or second is None or bool(set(first) & set(second))
