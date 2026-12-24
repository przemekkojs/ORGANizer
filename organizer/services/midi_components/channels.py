"""Logical channel planning for MIDI devices."""
import logging

from midi.constants import (
    COMBINATION_LOGICAL_CHANNEL,
    DEVICE_LOGICAL_CHANNELS,
    RESERVED_LOGICAL_CHANNELS,
)
from midi.exceptions import InvalidChannelAssignment
from organizer.models import input_device_ids, is_assigned, zoned_devices
from organizer.services.midi_components.context import MidiContext

logger = logging.getLogger("organizer.services.midi_service")


class ChannelPlanner:
    def __init__(self, context: MidiContext) -> None:
        self._ctx = context

    @property
    def organ_service(self):
        return self._ctx.organ_service

    @property
    def driver(self):
        return self._ctx.driver

    def suggested_channel(
        self, device_id: str, excluding_keyboard_id: str | None = None
    ) -> int:
        keyboards = self.organ_service.state.keyboards
        others = [k for k in keyboards if k.object_id != excluding_keyboard_id]
        moving = [k for k in keyboards if k.object_id == excluding_keyboard_id]
        # On a divided device every keyboard has its own channel.
        zoned = zoned_devices(others) | {
            i.device_id for k in moving for i in k.inputs[1:]}
        if any(k.inputs for k in moving):
            zoned.add(device_id)
        same_device = next(
            (
                item.channel
                for item in self.organ_service.state.keyboards
                if is_assigned(device_id)
                and device_id not in zoned
                and item.device_id == device_id
                and item.object_id != excluding_keyboard_id
            ),
            None,
        )
        if same_device is not None:
            return same_device
        reservations = self.driver.reserved_channels
        if (is_assigned(device_id) and device_id in reservations
                and (device_id not in zoned or reservations[device_id]
                     not in {k.channel for k in others})):
            reserved = reservations[device_id]
            if reserved in RESERVED_LOGICAL_CHANNELS:
                raise ValueError(
                    f"Logical channel {reserved} is reserved for another system"
                )
            return reserved
        occupied = {
            channel
            for channel in reservations.values()
            if channel in DEVICE_LOGICAL_CHANNELS
        }
        occupied.update(
            item.channel
            for item in self.organ_service.state.keyboards
            if item.object_id != excluding_keyboard_id
        )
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

    def channel_holders(
        self, device_id: str, channel: int, keyboard_id: str | None = None
    ) -> list[tuple[str, tuple[str, ...]]]:
        """Who keeps ``device_id`` off ``channel``: ``(device id, keyboard ids)``.

        ``keyboard_id`` is the keyboard being assigned. A device id of ``""``
        is a keyboard without a device; no keyboard ids is a device that only
        has the channel reserved.
        """
        holders: dict[str, list[str]] = {}
        for keyboard in self.organ_service.state.keyboards:
            if keyboard.object_id == keyboard_id or keyboard.channel != channel:
                continue
            if is_assigned(device_id) and keyboard.device_id == device_id:
                continue
            holders.setdefault(keyboard.device_id, []).append(keyboard.object_id)
        for other, reserved in self.driver.reserved_channels.items():
            if (other != device_id and reserved == channel
                    and other != self.abandoned_device(keyboard_id, device_id)):
                holders.setdefault(other, [])
        return [(other, tuple(ids)) for other, ids in holders.items()]

    def abandoned_device(
        self, keyboard_id: str | None, device_id: str
    ) -> str | None:
        """The device nothing uses any more once the keyboard moves to ``device_id``."""
        state = self.organ_service.state
        keyboard = next(
            (k for k in state.keyboards if k.object_id == keyboard_id), None)
        if keyboard is None:
            return None
        old = keyboard.device_id
        if not is_assigned(old) or old == device_id:
            return None
        used = input_device_ids(k for k in state.keyboards if k is not keyboard)
        used |= {i.device_id for i in keyboard.inputs[1:]}
        used |= self._cc_controller_device_ids()
        if state.combinations is not None:
            used.add(state.combinations.device_id)
        return None if old in used else old

    def validate_channel_assignment(self, device_id: str, channel: int) -> None:
        if (
            not isinstance(channel, int)
            or isinstance(channel, bool)
            or channel not in DEVICE_LOGICAL_CHANNELS
        ):
            raise ValueError(
                f"Logical channels {', '.join(map(str, sorted(RESERVED_LOGICAL_CHANNELS)))} "
                "are reserved"
            )
        for assigned_device, assigned_channel in self.driver.reserved_channels.items():
            if assigned_device != device_id and assigned_channel == channel:
                raise ValueError(f"Logical channel {channel} is already assigned")

    def _cc_controller_device_ids(self) -> set[str]:
        state = self.organ_service.state
        devices = {item.device_id for item in state.swells}
        devices.update(item.device_id for item in state.general_swells)
        if state.crescendo is not None:
            devices.add(state.crescendo.device_id)
        return {item for item in devices if is_assigned(item)}

    def _preferred_channel(self, device_id: str) -> int | None:
        keyboard = next(
            (
                item
                for item in self.organ_service.state.keyboards
                if item.device_id == device_id
            ),
            None,
        )
        combination = self.organ_service.state.combinations
        keyboard_inputs = input_device_ids(self.organ_service.state.keyboards)
        if (
            combination is not None
            and combination.device_id == device_id
        ):
            if device_id in keyboard_inputs:
                raise InvalidChannelAssignment(
                    "A Combinations device cannot share a MIDI endpoint with "
                    "a keyboard"
                )
            return COMBINATION_LOGICAL_CHANNEL
        if keyboard is not None:
            if keyboard.channel not in DEVICE_LOGICAL_CHANNELS:
                raise InvalidChannelAssignment(
                    f"Keyboard '{keyboard.name}' uses reserved logical channel "
                    f"{keyboard.channel}"
                )
            return keyboard.channel

        saved_channel = self.driver.reserved_channels.get(device_id)
        # A device that is no keyboard's own gives up a saved channel that a
        # keyboard has taken.
        if saved_channel in {
                item.channel for item in self.organ_service.state.keyboards}:
            saved_channel = None
        if saved_channel in DEVICE_LOGICAL_CHANNELS:
            return saved_channel
        if (
            saved_channel == COMBINATION_LOGICAL_CHANNEL
            and device_id in self._cc_controller_device_ids()
        ):
            return saved_channel
        if saved_channel in RESERVED_LOGICAL_CHANNELS:
            # LOG: logger.warning(
            # LOG:     "Ignoring saved MIDI channel %s for %s because it is reserved",
            # LOG:     saved_channel,
            # LOG:     device_id,
            # LOG: )
            pass  # LOG: placeholder
        occupied = {
            channel
            for other_id, channel in self.driver.reserved_channels.items()
            if other_id != device_id and channel in DEVICE_LOGICAL_CHANNELS
        }
        occupied.update(
            channel
            for other_id, channel in self.driver.assignments.items()
            if other_id != device_id and channel in DEVICE_LOGICAL_CHANNELS
        )
        occupied.update(item.channel for item in self.organ_service.state.keyboards)
        available = next(
            (
                channel
                for channel in DEVICE_LOGICAL_CHANNELS
                if channel not in occupied
            ),
            None,
        )
        if available is None:
            raise InvalidChannelAssignment(
                "All non-reserved logical MIDI channels are assigned"
            )
        return available
