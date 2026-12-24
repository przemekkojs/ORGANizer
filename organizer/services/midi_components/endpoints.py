"""MIDI endpoint configuration, connection status and device registration."""
import logging
import threading
from collections.abc import Callable
from dataclasses import replace

from midi import (
    DeviceConnectionError,
    MidiDevice,
    MidiDeviceInfo,
    MidiEndpointInfo,
)
from midi.constants import COMBINATION_LOGICAL_CHANNEL, RESERVED_LOGICAL_CHANNELS
from midi.exceptions import InvalidChannelAssignment, MissingDeviceError
from organizer.models import OrganState, input_device_ids, is_assigned
from organizer.services.midi_components.context import MidiContext
from organizer.services.midi_components.helpers import (
    make_device as _make_device,
)

# Keep the original logger name so log output and caplog filters are unchanged.
logger = logging.getLogger("organizer.services.midi_service")


class EndpointManager:
    def __init__(
        self,
        context: MidiContext,
        *,
        preferred_channel: Callable[[str], int | None],
        cc_controller_device_ids: Callable[[], set[str]],
        effective_info: Callable[[MidiDeviceInfo, set[str]], MidiDeviceInfo],
        owning_profile_id: Callable[[str], str],
        apply_couplers: Callable[[OrganState], None],
        report_error: Callable[[str], None],
    ) -> None:
        self._ctx = context
        self._preferred_channel = preferred_channel
        self._cc_controller_device_ids = cc_controller_device_ids
        self._effective_info = effective_info
        self._owning_profile_id = owning_profile_id
        self._apply_couplers = apply_couplers
        self._report_error = report_error

    @property
    def organ_service(self):
        return self._ctx.organ_service

    @property
    def driver(self):
        return self._ctx.driver

    @property
    def _lock(self) -> threading.RLock:
        return self._ctx.lock

    @property
    def _endpoint_config_lock(self) -> threading.Lock:
        return self._ctx.endpoint_config_lock

    @property
    def _infos(self) -> dict[str, MidiDeviceInfo]:
        return self._ctx.infos

    @property
    def _input_endpoints(self) -> dict[str, MidiEndpointInfo]:
        return self._ctx.input_endpoints

    @property
    def _output_endpoints(self) -> dict[str, MidiEndpointInfo]:
        return self._ctx.output_endpoints

    @property
    def _devices(self) -> dict[str, MidiDevice]:
        return self._ctx.devices

    @property
    def _available_ids(self) -> set[str]:
        return self._ctx.available_ids

    @property
    def _reported_output_failures(self) -> set[str]:
        return self._ctx.reported_output_failures

    def is_connected(self, device_id: str) -> bool:
        with self._lock:
            device = self._devices.get(device_id)
            return bool(device and device.connected)

    def is_input_connected(self, device_id: str) -> bool:
        with self._lock:
            device = self._devices.get(device_id)
            return bool(device and device.input_connected)

    def is_output_connected(self, device_id: str) -> bool:
        with self._lock:
            device = self._devices.get(device_id)
            return bool(device and device.output_connected)

    def is_registered(self, device_id: str) -> bool:
        with self._lock:
            return device_id in self._devices

    def endpoint_status(self, device_id: str) -> tuple[str, str]:
        with self._lock:
            info = self._infos.get(device_id)
            device = self._devices.get(device_id)
        input_status = (
            "Not configured"
            if info is None or info.input_name is None
            else "Connected"
            if device is not None and device.input_connected
            else "Disconnected"
        )
        output_status = (
            "Not configured"
            if info is None or info.output_name is None
            else "Connected"
            if device is not None and device.output_connected
            else "Disconnected"
        )
        return input_status, output_status

    def is_available(self, device_id: str) -> bool:
        with self._lock:
            return device_id in self._available_ids

    def device_status(self, device_id: str) -> str:
        if self.is_connected(device_id):
            return "Connected"
        if (
            device_id in self.driver.connection_errors
            or device_id in self._devices
        ):
            return "Offline"
        if self.is_available(device_id):
            return "Available"
        return "Offline"

    def _configure_device_endpoints(
        self,
        device_id: str,
        input_endpoint_id: str | None,
        output_endpoint_id: str | None,
    ) -> None:
        with self._endpoint_config_lock:
            with self._lock:
                current = self._infos.get(device_id)
                if current is None:
                    raise MissingDeviceError(
                        f"MIDI device '{device_id}' is not configured"
                    )
                input_endpoint = (
                    self._input_endpoints.get(input_endpoint_id)
                    if input_endpoint_id is not None
                    else None
                )
                output_endpoint = (
                    self._output_endpoints.get(output_endpoint_id)
                    if output_endpoint_id is not None
                    else None
                )
                if input_endpoint_id is not None and input_endpoint is None:
                    raise ValueError(
                        "The selected MIDI input endpoint is unavailable"
                    )
                if output_endpoint_id is not None and output_endpoint is None:
                    raise ValueError(
                        "The selected MIDI output endpoint is unavailable"
                    )
                updated = replace(
                    current,
                    input_name=input_endpoint.name if input_endpoint else None,
                    output_name=output_endpoint.name if output_endpoint else None,
                    input_port=(
                        input_endpoint.port_index if input_endpoint else None
                    ),
                    output_port=(
                        output_endpoint.port_index if output_endpoint else None
                    ),
                    input_id=input_endpoint.stable_id if input_endpoint else None,
                    output_id=(
                        output_endpoint.stable_id if output_endpoint else None
                    ),
                )
                self._infos[device_id] = updated
                device = self._devices.get(device_id)
                saved_infos = list(self._infos.values())

            self.organ_service.set_device_infos(saved_infos)
            self.driver.save_device_endpoint_assignment(
                device_id,
                input_name=updated.input_name,
                output_name=updated.output_name,
                input_id=updated.input_id,
                output_id=updated.output_id,
            )
            if device is not None:
                try:
                    device.update_info(updated)
                except DeviceConnectionError as exc:
                    self.driver.connection_errors[device_id] = exc
                    raise
                else:
                    if (
                        (updated.input_name is None or device.input_connected)
                        and (updated.output_name is None or device.output_connected)
                    ):
                        self.driver.connection_errors.pop(device_id, None)
                        self._reported_output_failures.discard(device_id)

    def _set_endpoint_connection(
        self, device_id: str, direction: str, connected: bool
    ) -> None:
        if direction not in {"input", "output"}:
            raise ValueError("MIDI endpoint direction must be 'input' or 'output'")
        with self._lock:
            info = self._infos.get(device_id)
            device = self._devices.get(device_id)
        if info is None or device is None:
            raise MissingDeviceError(
                f"MIDI device '{device_id}' is not registered"
            )
        endpoint_name = info.input_name if direction == "input" else info.output_name
        if connected:
            if endpoint_name is None:
                raise DeviceConnectionError(
                    f"MIDI {direction} endpoint is not configured for '{info.name}'"
                )
            if direction == "input":
                device.connect_input()
            else:
                device.connect_output()
            self.driver.connection_errors.pop(device_id, None)
            self._reported_output_failures.discard(device_id)
            return
        if direction == "input":
            device.disconnect_input()
        else:
            device.disconnect_output()

    @staticmethod
    def _resolve_endpoint(
        endpoints: dict[str, MidiEndpointInfo],
        stable_id: str | None,
        name: str | None,
    ) -> MidiEndpointInfo | None:
        if stable_id is not None:
            endpoint = endpoints.get(stable_id)
            if endpoint is not None:
                return endpoint
        if name is None:
            return None
        return next(
            (endpoint for endpoint in endpoints.values() if endpoint.name == name),
            None,
        )

    def _register_assigned_devices(
        self, infos: list[MidiDeviceInfo] | None = None
    ) -> None:
        if infos is not None:
            for item in infos:
                self._infos.setdefault(item.device_id, item)
        assigned_ids = self._assigned_device_ids()
        registered_ids = {item.device_id for item in self.driver.devices}
        for device_id in registered_ids - assigned_ids:
            self.driver.unregister_device(device_id)
            self._devices.pop(device_id, None)
        self._clear_reserved_channel_reservations()
        self._clear_reservations_of_keyboard_channels()
        registered_ids = {item.device_id for item in self.driver.devices}
        # Devices without a keyboard move out of the keyboards' way first.
        primary = {item.device_id for item in self.organ_service.state.keyboards}
        for device_id in sorted(assigned_ids & registered_ids,
                                key=lambda item: item in primary):
            channel = self._preferred_channel(device_id)
            if (
                channel is not None
                and self.driver.assignments.get(device_id) != channel
            ):
                self.driver.assign_channel(device_id, channel)
        for device_id in assigned_ids - registered_ids:
            info = self._infos.get(device_id)
            if info is None:
                continue
            effective = self._effective_info(info, assigned_ids)
            self.driver.save_device_endpoint_assignment(
                device_id,
                input_name=effective.input_name,
                output_name=effective.output_name,
                input_id=effective.input_id,
                output_id=effective.output_id,
            )
            device = _make_device(effective)
            self._devices[device_id] = device
            try:
                self.driver.register_device(
                    device, channel=self._preferred_channel(device_id)
                )
            except (DeviceConnectionError, InvalidChannelAssignment) as exc:
                # LOG: logger.warning("Could not register MIDI device %s: %s", device_id, exc)
                self._report_error(
                    f"Could not register MIDI device {info.name}: {exc}"
                )
                if isinstance(exc, DeviceConnectionError):
                    self.driver.connection_errors[device_id] = exc
        self._apply_couplers(self.organ_service.state)

    def _send_cc(self, device_id: str, cc: int, value: int) -> None:
        with self._lock:
            device = self._devices.get(device_id)
            channel = self.driver.assignments.get(device_id)
            if channel is None:
                raise MissingDeviceError(
                    f"MIDI device '{device_id}' has no logical channel assignment"
                )
            message = [0xB0 | (channel - 1), cc, value]
        self.driver.send_virtual_message(message)
        if device is None or not device.output_connected:
            raise DeviceConnectionError(
                f"MIDI output endpoint for '{device_id}' is offline"
            )
        self.driver.process_external_message(message)
        self._reported_output_failures.discard(device_id)

    def _assigned_device_ids(self) -> set[str]:
        state = self.organ_service.state
        assigned = input_device_ids(state.keyboards)
        assigned.update(item.device_id for item in state.swells)
        assigned.update(item.device_id for item in state.general_swells)
        if state.combinations is not None:
            assigned.add(state.combinations.device_id)
        if state.crescendo is not None:
            assigned.add(state.crescendo.device_id)
        claimed = set(assigned)
        for assignment in state.midi_assignments.values():
            if assignment.device_ids is None:
                candidates = [
                    info.device_id
                    for info in tuple(self._infos.values())
                    if info.input_name is not None
                ]
            else:
                candidates = assignment.device_ids
            for device_id in candidates:
                # An input another consumer already opens stays as it is, so
                # the same port is never opened by two devices.
                assigned.add(
                    device_id
                    if device_id in claimed
                    else self._owning_profile_id(device_id)
                )
        return {item for item in assigned if is_assigned(item)}

    def _clear_reservations_of_keyboard_channels(self) -> None:
        """A channel written down for a device that is not registered must not
        block the keyboard that has that channel now."""
        keyboards = self.organ_service.state.keyboards
        own: dict[str, int] = {}
        for keyboard in keyboards:
            own.setdefault(keyboard.device_id, keyboard.channel)
        taken = {keyboard.channel for keyboard in keyboards}
        registered = {item.device_id for item in self.driver.devices}
        for device_id, channel in self.driver.reserved_channels.items():
            if (device_id not in registered and channel in taken
                    and own.get(device_id) != channel):
                self.driver.clear_channel_reservation(device_id)

    def _clear_reserved_channel_reservations(self) -> None:
        combination = self.organ_service.state.combinations
        combination_device_id = (
            combination.device_id if combination is not None else None
        )
        controller_device_ids = self._cc_controller_device_ids()
        for device_id, channel in self.driver.reserved_channels.items():
            if channel not in RESERVED_LOGICAL_CHANNELS:
                continue
            if (
                channel == COMBINATION_LOGICAL_CHANNEL
                and (
                    device_id == combination_device_id
                    or device_id in controller_device_ids
                )
            ):
                continue
            self.driver.clear_channel_reservation(device_id)
