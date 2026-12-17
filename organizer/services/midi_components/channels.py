"""Logical channel planning for MIDI devices."""
import logging

from midi.constants import (
    COMBINATION_LOGICAL_CHANNEL,
    DEVICE_LOGICAL_CHANNELS,
    RESERVED_LOGICAL_CHANNELS,
)
from midi.exceptions import InvalidChannelAssignment
from organizer.models import is_assigned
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
        same_device = next(
            (
                item.channel
                for item in self.organ_service.state.keyboards
                if is_assigned(device_id)
                and item.device_id == device_id
                and item.object_id != excluding_keyboard_id
            ),
            None,
        )
        if same_device is not None:
            return same_device
        reservations = self.driver.reserved_channels
        if is_assigned(device_id) and device_id in reservations:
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
        if (
            combination is not None
            and combination.device_id == device_id
        ):
            if keyboard is not None:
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
