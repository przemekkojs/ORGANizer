from typing import Any, Protocol

from midi.constants import STATUS_CHANNEL_MASK, STATUS_COMMAND_MASK


class ChannelMappingStrategy(Protocol):
    def to_logical_channel(
        self, device_id: str, physical_channel: int, assigned_channel: int
    ) -> int: ...

    def to_physical_channel(
        self,
        device_id: str,
        logical_channel: int,
        assigned_channel: int,
        last_physical_channel: int | None,
    ) -> int: ...


class AssignedChannelMapping:
    def to_logical_channel(
        self, device_id: str, physical_channel: int, assigned_channel: int
    ) -> int:
        del device_id, physical_channel
        return assigned_channel - 1

    def to_physical_channel(
        self,
        device_id: str,
        logical_channel: int,
        assigned_channel: int,
        last_physical_channel: int | None,
    ) -> int:
        del device_id, logical_channel
        return (
            last_physical_channel
            if last_physical_channel is not None
            else assigned_channel - 1
        )


def map_to_logical(driver: Any, device_id: str, message: list[int]) -> list[int]:
    packet = message.copy()
    status = packet[0]
    if 0x80 <= status < 0xF0:
        physical_channel = status & STATUS_CHANNEL_MASK
        driver._last_physical_channel[device_id] = physical_channel
        driver._preferences[device_id]["last_physical_channel"] = physical_channel
        logical = driver.channel_mapping_strategy.to_logical_channel(
            device_id, physical_channel, driver._channels[device_id]
        )
        driver._validate_internal_channel(logical)
        packet[0] = (status & STATUS_COMMAND_MASK) | logical
    return packet


def map_to_physical(
    driver: Any,
    device_id: str,
    message: list[int],
    logical_channel: int | None,
) -> list[int]:
    packet = message.copy()
    status = packet[0]
    if 0x80 <= status < 0xF0:
        channel = (
            status & STATUS_CHANNEL_MASK
            if logical_channel is None
            else logical_channel
        )
        physical = driver.channel_mapping_strategy.to_physical_channel(
            device_id,
            channel,
            driver._channels[device_id],
            driver._last_physical_channel.get(device_id),
        )
        driver._validate_internal_channel(physical)
        packet[0] = (status & STATUS_COMMAND_MASK) | physical
    return packet
