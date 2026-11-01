import uuid
from pathlib import Path
from typing import Any

from midi.config import ConfigStore
from midi.device import MidiDeviceInfo
from organizer.models import (
    ControllerObject,
    Coupler,
    GeneralSwellObject,
    OrganKeyboard,
    OrganState,
    Voice,
)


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
        self.device_infos = self._read_device_infos(data.get("midi_devices", []))

        if not self.state.couplers:
            self._regenerate_couplers()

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
        if keyboard_type == "Pedal" and any(
            item.keyboard_type == "Pedal" for item in self.state.keyboards
        ):
            raise ValueError("Only one Pedal keyboard can exist")
        if channel is None:
            channel = self.suggested_channel(device_id)
        if not 1 <= channel <= 16:
            raise ValueError("Logical channel must be between 1 and 16")
        self._validate_channel_assignment(device_id, channel)
        keyboard = OrganKeyboard(
            object_id=_new_id(),
            name=name,
            keyboard_type=keyboard_type,
            device_id=device_id,
            channel=channel,
        )
        self.state.keyboards.append(keyboard)
        self._regenerate_couplers()
        self.save()
        return keyboard

    def remove_keyboard(self, object_id: str) -> None:
        self.state.keyboards = [
            item for item in self.state.keyboards if item.object_id != object_id
        ]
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
        if not 1 <= channel <= 16:
            raise ValueError("Logical channel must be between 1 and 16")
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
        return next(
            (channel for channel in range(1, 17) if channel not in occupied), 1
        )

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

    def add_controller(
        self,
        kind: str,
        name: str,
        device_id: str,
        cc: int = 11,
        *,
        note: int = 60,
    ) -> ControllerObject:
        name = _required_name(name)
        if kind != "Combinations" and not 0 <= cc <= 127:
            raise ValueError("MIDI CC must be between 0 and 127")
        if kind == "Combinations" and not 0 <= note <= 127:
            raise ValueError("MIDI note must be between 0 and 127")
        if kind == "Combinations":
            if self.state.combinations is not None:
                raise ValueError("Only one Combinations object can exist")
            controller = ControllerObject(
                _new_id(), name, device_id, cc, note=note
            )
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
        note: int | None = None,
    ) -> None:
        if kind == "Combinations" and cc is not None:
            raise ValueError("Combinations use MIDI notes, not CCs")
        controller = self._controller(kind, object_id)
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
        if note is not None:
            if not 0 <= note <= 127:
                raise ValueError("MIDI note must be between 0 and 127")
            controller.note = note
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
        keyboard = self._keyboard(keyboard_id)
        if keyboard.voices is None:
            keyboard.voices = []
        voice = Voice(_new_id(), _required_name(name))
        keyboard.voices.append(voice)
        self.save()
        return voice

    def enable_voices(self, keyboard_id: str) -> None:
        keyboard = self._keyboard(keyboard_id)
        if keyboard.voices is None:
            keyboard.voices = []
            self.save()

    def remove_voice(self, keyboard_id: str, voice_id: str) -> None:
        keyboard = self._keyboard(keyboard_id)
        if keyboard.voices is not None:
            keyboard.voices = [
                item for item in keyboard.voices if item.object_id != voice_id
            ]
        self.save()

    def remove_voices(self, keyboard_id: str) -> None:
        self._keyboard(keyboard_id).voices = None
        self.save()

    def update_voice(
        self,
        keyboard_id: str,
        voice_id: str,
        *,
        name: str | None = None,
        enabled: bool | None = None,
        midi_message: list[int] | None = None,
    ) -> None:
        keyboard = self._keyboard(keyboard_id)
        voice = next(
            item for item in (keyboard.voices or []) if item.object_id == voice_id
        )
        if name is not None:
            voice.name = _required_name(name)
        if enabled is not None:
            voice.enabled = enabled
        if midi_message is not None:
            if not midi_message or any(not 0 <= item <= 255 for item in midi_message):
                raise ValueError("MIDI message bytes must be between 0 and 255")
            voice.midi_message = midi_message
        self.save()

    def set_value(self, kind: str, object_id: str, value: int) -> list[ControllerObject]:
        if not 0 <= value <= 127:
            raise ValueError("MIDI value must be between 0 and 127")
        controller = self._controller(kind, object_id)
        controller.value = value
        changed = [controller]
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

        if status in {0x80, 0x90} and self.state.combinations is not None:
            combination = self.state.combinations
            if (
                combination.device_id == device_id
                and combination.note == message[1]
            ):
                return [combination]
        return []

    def set_device_infos(self, device_infos: list[MidiDeviceInfo]) -> None:
        self.device_infos = {item.device_id: item for item in device_infos}
        self.save()

    def save(self) -> None:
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
                        "input_port": item.input_port,
                        "output_port": item.output_port,
                    }
                    for item in self.device_infos.values()
                ],
            }
        )

    def export_configuration(self, path: str | Path) -> None:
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
                        "input_port": item.input_port,
                        "output_port": item.output_port,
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
        if not self.state.couplers:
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
        existing = {item.key: item.enabled for item in self.state.couplers}
        self.state.couplers = [
            Coupler(source.object_id, destination.object_id, shift,
                    existing.get((source.object_id, destination.object_id, shift), False))
            for destination in self.state.keyboards
            for source in self.state.keyboards
            for shift in (0, -12, 12)
        ]

    @staticmethod
    def _read_device_infos(value: Any) -> dict[str, MidiDeviceInfo]:
        if not isinstance(value, list):
            raise ValueError("MIDI device configuration must be a list")
        devices = {}
        for item in value:
            if not isinstance(item, dict):
                raise ValueError("Invalid MIDI device configuration")
            info = MidiDeviceInfo(
                device_id=_string(item, "device_id"),
                name=_string(item, "name"),
                input_name=_optional_string(item.get("input_name")),
                output_name=_optional_string(item.get("output_name")),
                input_port=_optional_port(item.get("input_port")),
                output_port=_optional_port(item.get("output_port")),
            )
            devices[info.device_id] = info
        return devices


def _new_id() -> str:
    return str(uuid.uuid4())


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


def _optional_port(value: Any) -> int | None:
    if value is not None and (
        not isinstance(value, int) or isinstance(value, bool) or value < 0
    ):
        raise ValueError("Invalid MIDI port index")
    return value
