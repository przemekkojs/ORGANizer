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
    OrganKeyboard,
    OrganState,
    Voice,
)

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
        self._voice_lock = threading.RLock()
        self.device_infos = self._read_device_infos(data.get("midi_devices", []))

        self._regenerate_couplers()
        self._sync_crescendo_routes()

    @property
    def config_path(self) -> Path | None:
        return self._store.path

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
        except Exception:
            if previous is None:
                self.state.combination_presets.pop(number)
            else:
                self.state.combination_presets[number] = previous
            raise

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

    def save(self) -> None:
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
            item.key: (item.enabled, item.crescendo_enabled)
            for item in self.state.couplers
        }
        couplers = []
        for destination in self.state.keyboards:
            for source in self.state.keyboards:
                for shift in (0, 12, -12):
                    enabled, crescendo_enabled = existing.get(
                        (source.object_id, destination.object_id, shift),
                        (False, False),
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
                        )
                    )
        self.state.couplers = couplers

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
