"""Where a keyboard is played from: devices, channels and key ranges."""
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from midi.zones import InputZone

MAX_TRANSPOSE = 127


@dataclass(frozen=True)
class KeyboardInput:
    device_id: str
    channel: int | None = None  # MIDI channel 1-16; None = any
    low: int = 0  # lowest and highest physical key
    high: int = 127
    transpose: int = 0  # semitones

    @property
    def is_plain(self) -> bool:
        """Every key of the device as it is."""
        return self == KeyboardInput(self.device_id)


def _is_int(value: Any, low: int, high: int) -> bool:
    return (isinstance(value, int) and not isinstance(value, bool)
            and low <= value <= high)


def validate_input(item: KeyboardInput) -> None:
    if not isinstance(item.device_id, str) or not item.device_id:
        raise ValueError("A keyboard input needs a MIDI device")
    if item.channel is not None and not _is_int(item.channel, 1, 16):
        raise ValueError("An input channel must be between 1 and 16, or any")
    if not (_is_int(item.low, 0, 127) and _is_int(item.high, 0, 127)
            and item.low <= item.high):
        raise ValueError("The lowest key of an input must not be above the highest")
    if not _is_int(item.transpose, -MAX_TRANSPOSE, MAX_TRANSPOSE):
        raise ValueError("Transposition must be between -127 and 127 semitones")


def input_to_dict(item: KeyboardInput) -> dict[str, Any]:
    default = KeyboardInput(item.device_id)
    return {"device_id": item.device_id, **{
        key: getattr(item, key)
        for key in ("channel", "low", "high", "transpose")
        if getattr(item, key) != getattr(default, key)
    }}


def read_inputs(value: Any, device_id: str) -> list[KeyboardInput]:
    """The stored ``inputs`` of a keyboard whose device is ``device_id``."""
    if value is None:
        return []
    if not isinstance(value, list) or any(not isinstance(i, dict) for i in value):
        raise ValueError("Invalid keyboard inputs")
    result = []
    for data in value:
        item = KeyboardInput(
            data.get("device_id"), data.get("channel"), data.get("low", 0),
            data.get("high", 127), data.get("transpose", 0))
        validate_input(item)
        result.append(item)
    if result and result[0].device_id != device_id:
        raise ValueError("The first keyboard input must be its device")
    return result


def effective_inputs(keyboard: Any) -> list[KeyboardInput]:
    if keyboard.inputs:
        return list(keyboard.inputs)
    return [KeyboardInput(keyboard.device_id)] if keyboard.device_id else []


def input_device_ids(keyboards: Iterable[Any]) -> set[str]:
    return {i.device_id for k in keyboards for i in effective_inputs(k)}


def zoned_devices(keyboards: Iterable[Any]) -> set[str]:
    """Devices whose notes are divided by inputs; every keyboard on one has
    its own logical channel."""
    return {i.device_id for k in keyboards for i in k.inputs}


def input_zones(keyboards: Iterable[Any]) -> list[InputZone]:
    keyboards = list(keyboards)
    zoned = zoned_devices(keyboards)
    return [
        InputZone(i.device_id, i.channel, i.low, i.high, i.transpose, k.channel)
        for k in keyboards
        for i in effective_inputs(k)
        if i.device_id in zoned
    ]
