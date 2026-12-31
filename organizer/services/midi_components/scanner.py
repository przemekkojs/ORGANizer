"""Device discovery: rescans, scan listeners and input-only profile pairing."""
import logging
import queue
import threading
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from midi import (
    DeviceConnectionError,
    MidiDevice,
    MidiDeviceInfo,
    MidiEndpointDirection,
    MidiEndpointInfo,
)
from midi.constants import PROGRAM_CHANGE, STATUS_CHANNEL_MASK, STATUS_COMMAND_MASK
from midi.switches import SwitchDecoder
from midi.traffic import describe_endpoint, log_rx
from organizer.models import OrganState, is_assigned
from organizer.services.midi_components.context import MidiContext
from organizer.services.midi_components.endpoints import EndpointManager
from organizer.services.midi_components.helpers import (
    matches_scan as _matches_scan,
)

# Keep the original logger name so log output and caplog filters are unchanged.
logger = logging.getLogger("organizer.services.midi_service")


def owning_profile_id(
    infos: dict[str, MidiDeviceInfo], device_id: str
) -> str:
    """The profile that pairs ``device_id``'s input with an output, else itself."""
    info = infos.get(device_id)
    if info is None or info.output_name is not None:
        return device_id
    owners = sorted(
        candidate.device_id
        for candidate in infos.values()
        if candidate.device_id != device_id
        and candidate.output_name is not None
        and (
            (
                candidate.input_id is not None
                and candidate.input_id == info.input_id
            )
            or (
                candidate.input_name is not None
                and candidate.input_name == info.input_name
            )
        )
    )
    return owners[0] if owners else device_id


class DeviceScanner:
    def __init__(
        self,
        context: MidiContext,
        *,
        assigned_device_ids: Callable[[], set[str]],
        register_assigned_devices: Callable[[list[MidiDeviceInfo] | None], None],
        apply_couplers: Callable[[OrganState], None],
        report_error: Callable[[str], None],
        report_virtual_midi_unavailable: Callable[[str], None],
    ) -> None:
        self._ctx = context
        self._assigned_device_ids = assigned_device_ids
        self._register_assigned_devices = register_assigned_devices
        self._apply_couplers = apply_couplers
        self._report_error = report_error
        self._report_virtual_midi_unavailable = report_virtual_midi_unavailable
        self._cc_seen: dict[tuple[str, int], tuple[int, int]] = {}

    _resolve_endpoint = staticmethod(EndpointManager._resolve_endpoint)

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
    def _infos(self) -> dict[str, MidiDeviceInfo]:
        return self._ctx.infos

    @property
    def _input_endpoints(self) -> dict[str, MidiEndpointInfo]:
        return self._ctx.input_endpoints

    @_input_endpoints.setter
    def _input_endpoints(self, value: dict[str, MidiEndpointInfo]) -> None:
        self._ctx.input_endpoints = value

    @property
    def _output_endpoints(self) -> dict[str, MidiEndpointInfo]:
        return self._ctx.output_endpoints

    @_output_endpoints.setter
    def _output_endpoints(self, value: dict[str, MidiEndpointInfo]) -> None:
        self._ctx.output_endpoints = value

    @property
    def _devices(self) -> dict[str, MidiDevice]:
        return self._ctx.devices

    @property
    def _available_ids(self) -> set[str]:
        return self._ctx.available_ids

    @_available_ids.setter
    def _available_ids(self, value: set[str]) -> None:
        self._ctx.available_ids = value

    @property
    def _reported_output_failures(self) -> set[str]:
        return self._ctx.reported_output_failures

    def _with_lock(self, operation: Callable[[], Any]) -> Any:
        with self._lock:
            return operation()

    def _rescan(self) -> list[MidiDeviceInfo]:
        infos = self.driver.available_devices()
        input_endpoints = {
            item.input_id: MidiEndpointInfo(
                item.input_id,
                item.input_name,
                MidiEndpointDirection.INPUT,
                item.input_port,
            )
            for item in infos
            if item.input_id is not None
            and item.input_name is not None
            and item.input_port is not None
        }
        output_endpoints = {
            item.output_id: MidiEndpointInfo(
                item.output_id,
                item.output_name,
                MidiEndpointDirection.OUTPUT,
                item.output_port,
            )
            for item in infos
            if item.output_id is not None
            and item.output_name is not None
            and item.output_port is not None
        }
        with self._lock:
            self._input_endpoints = input_endpoints
            self._output_endpoints = output_endpoints
            for item in infos:
                self._infos.setdefault(item.device_id, item)
            for device_id in self._assigned_device_ids() - self._infos.keys():
                settings = self.driver._preferences.get(device_id, {})
                name = settings.get("name")
                if not isinstance(name, str) or not name:
                    name = device_id
                self._infos[device_id] = MidiDeviceInfo(
                    device_id=device_id,
                    name=name,
                    input_name=None,
                    output_name=None,
                    input_port=None,
                    output_port=None,
                )
                # LOG: logger.warning(
                # LOG:     "MIDI device '%s' has no saved endpoint assignment; "
                # LOG:     "configure its input and output manually.",
                # LOG:     name,
                # LOG: )
            self._available_ids = {
                info.device_id
                for info in self._infos.values()
                if (
                    info.input_name is not None
                    and self._resolve_endpoint(
                        self._input_endpoints, info.input_id, info.input_name
                    )
                    is not None
                )
                or (
                    info.output_name is not None
                    and self._resolve_endpoint(
                        self._output_endpoints, info.output_id, info.output_name
                    )
                    is not None
                )
            }
            configured_infos = self._infos.copy()
        registered = {item.device_id: item for item in self.driver.devices}
        assigned_now = self._assigned_device_ids()

        for device_id, device in registered.items():
            info = configured_infos.get(device_id)
            if info is None:
                device.disconnect()
                continue
            input_endpoint = self._resolve_endpoint(
                self._input_endpoints, info.input_id, info.input_name
            )
            output_endpoint = self._resolve_endpoint(
                self._output_endpoints, info.output_id, info.output_name
            )
            refreshed_info = replace(
                info,
                input_port=(
                    input_endpoint.port_index if input_endpoint is not None else None
                ),
                output_port=(
                    output_endpoint.port_index
                    if output_endpoint is not None
                    else None
                ),
                input_id=(
                    input_endpoint.stable_id
                    if input_endpoint is not None
                    else info.input_id
                ),
                output_id=(
                    output_endpoint.stable_id
                    if output_endpoint is not None
                    else info.output_id
                ),
            )
            self._infos[device_id] = refreshed_info
            device.disconnect()
            try:
                device.update_info(
                    self._effective_info(refreshed_info, assigned_now)
                )
                device.connect()
                self.driver.connection_errors.pop(device_id, None)
                self._reported_output_failures.discard(device_id)
            except DeviceConnectionError as exc:
                self.driver.connection_errors[device_id] = exc
                # LOG: logger.warning("%s", exc)

        if not self.driver.running:
            self.driver.start()
            if self.driver.virtual_midi_error:
                # LOG: logger.error(
                # LOG:     "Virtual MIDI endpoints are unavailable: %s",
                # LOG:     self.driver.virtual_midi_error,
                # LOG: )
                self._report_error(self.driver.virtual_midi_error)
                self._report_virtual_midi_unavailable(self.driver.virtual_midi_error)

        self._with_lock(lambda: self._register_assigned_devices(infos))
        self._apply_couplers(self.organ_service.state)
        return infos

    def _effective_info(
        self, info: MidiDeviceInfo, assigned: set[str]
    ) -> MidiDeviceInfo:
        """An input-only device answers through its profile's paired output
        unless that profile is registered on its own."""
        if info.output_name is not None:
            return info
        owner_id = self._owning_profile_id(info.device_id)
        if owner_id == info.device_id or owner_id in assigned:
            return info
        with self._lock:
            owner = self._infos.get(owner_id)
        if owner is None:
            return info
        return replace(
            info,
            output_name=owner.output_name,
            output_id=owner.output_id,
            output_port=owner.output_port,
        )

    def _owning_profile_id(self, device_id: str) -> str:
        """Map an input-only device to the profile that pairs its input with an output."""
        with self._lock:
            return owning_profile_id(self._infos, device_id)

    def _pedal_ccs(
        self, endpoints: list[MidiDeviceInfo]
    ) -> dict[str, set[int]]:
        """Per endpoint, the CCs of the swells and the Crescendo on it."""
        state = self.organ_service.state
        pedals = [
            pedal
            for pedal in (state.crescendo, *state.swells, *state.general_swells)
            if pedal is not None and is_assigned(pedal.device_id)
        ]
        with self._lock:
            infos = self._infos.copy()
        for info in endpoints:
            infos.setdefault(info.device_id, info)
        return {
            info.device_id: {
                pedal.cc
                for pedal in pedals
                if owning_profile_id(infos, pedal.device_id)
                == owning_profile_id(infos, info.device_id)
            }
            for info in endpoints
        }

    def _record_cc(self, device_id: str, message: list[int]) -> None:
        if len(message) != 3 or message[0] & STATUS_COMMAND_MASK != 0xB0:
            return
        cc, value = message[1], message[2]
        if cc in (0, 32) or cc >= 120:  # bank select and channel mode
            return
        seen = self._cc_seen
        low, high = seen.get((device_id, cc), (value, value))
        seen[device_id, cc] = (min(low, value), max(high, value))

    def _wait_for_message(
        self,
        cancel_event: threading.Event,
        *,
        message_kind: str,
        programs: list[tuple[MidiDeviceInfo, int, int]] | None = None,
    ) -> tuple[MidiDeviceInfo, list[int]] | None:
        """The first message of ``message_kind``. A switch scan also lists in
        ``programs`` every program change heard as (endpoint, channel, program):
        those presses happened even if the scan is then cancelled."""
        infos = self.driver.available_devices()
        detected: queue.Queue[tuple[MidiDeviceInfo, list[int]]] = queue.Queue(
            maxsize=1
        )
        ports: list[Any] = []
        remove_listeners: list[Callable[[], None]] = []

        with self._lock:
            registered_devices = self._devices.copy()
        # NRPNs arrive in parts, assembled per endpoint.
        decoders: dict[str, SwitchDecoder] = {}
        ignored_ccs = (
            self._pedal_ccs(infos) if message_kind == "switch" else {}
        )

        def record_message(endpoint: MidiDeviceInfo, message: list[int]) -> None:
            if cancel_event.is_set():
                return
            if message_kind == "cc range":  # collects until cancelled
                self._record_cc(endpoint.device_id, message)
                return
            decoder = decoders.setdefault(endpoint.device_id, SwitchDecoder())
            match = _matches_scan(
                message, message_kind, decoder,
                ignored_ccs.get(endpoint.device_id))
            if match is None:
                return
            if (
                programs is not None
                and match[0] & STATUS_COMMAND_MASK == PROGRAM_CHANGE
            ):
                programs.append((
                    endpoint,
                    (match[0] & STATUS_CHANNEL_MASK) + 1,
                    match[1],
                ))

            try:
                detected.put_nowait((endpoint, list(match)))
            except queue.Full:
                pass

        def on_message(
            event: Any, timestamp: float = 0.0, *, endpoint: MidiDeviceInfo
        ) -> None:
            del timestamp
            message = event
            if (
                isinstance(event, tuple)
                and len(event) == 2
                and isinstance(event[0], (list, tuple, bytes, bytearray))
            ):
                message = event[0]
            try:
                packet = [int(value) for value in message]
            except (TypeError, ValueError):
                # LOG: logger.warning("Ignoring malformed MIDI scan message")
                return
            # LOG: log_rx(
            # LOG:     describe_endpoint(
            # LOG:         endpoint.name, endpoint.device_id, endpoint.input_name
            # LOG:     ),
            # LOG:     "ORGANizer (scan)",
            # LOG:     packet,
            # LOG: )
            record_message(endpoint, packet)

        try:
            for info in infos:
                if cancel_event.is_set():
                    return None

                if info.input_port is None:
                    continue

                registered_device = registered_devices.get(info.device_id)

                if (
                    registered_device is not None
                    and registered_device.input_connected
                    and registered_device.input_enabled
                ):
                    try:
                        remove_listener = registered_device.add_message_listener(
                            lambda message, endpoint=info: record_message(
                                endpoint, message
                            )
                        )
                        remove_listeners.append(remove_listener)
                    except Exception:
                        # LOG: logger.exception(
                        # LOG:     "Could not register MIDI listener for %s",
                        # LOG:     info.input_name,
                        # LOG: )
                        pass  # LOG: placeholder
                    continue

                midi_in = None

                try:
                    midi_in = self.driver._rtmidi.MidiIn()
                    names = midi_in.get_ports()

                    if (info.input_port >= len(names) or names[info.input_port] != info.input_name):
                        continue

                    if cancel_event.is_set():
                        return None

                    if message_kind == "switch":
                        # rtmidi drops SysEx unless told otherwise.
                        ignore_types = getattr(midi_in, "ignore_types", None)
                        if ignore_types is not None:
                            ignore_types(sysex=False, timing=True)

                    midi_in.open_port(info.input_port)
                    ports.append(midi_in)
                    midi_in.set_callback(
                        lambda event, timestamp=0.0, endpoint=info: on_message(
                            event, timestamp, endpoint=endpoint
                        )
                    )

                except Exception:
                    # LOG: logger.exception(
                    # LOG:     "Could not open MIDI input port '%s' (device_id=%s, port=%s)",
                    # LOG:     info.input_name,
                    # LOG:     info.device_id,
                    # LOG:     info.input_port,
                    # LOG: )

                    if midi_in is not None and midi_in not in ports:
                        MidiDevice._close_port(midi_in, cancel_callback=True)

            while not cancel_event.is_set():
                try:
                    return detected.get(timeout=0.1)
                except queue.Empty:
                    continue

            return None

        finally:
            for remove_listener in remove_listeners:
                try:
                    remove_listener()
                except Exception:
                    # LOG: logger.exception("Could not remove MIDI message listener")
                    pass  # LOG: placeholder

            for midi_in in ports:
                try:
                    MidiDevice._close_port(midi_in, cancel_callback=True)
                except Exception:
                    # LOG: logger.exception("Could not close MIDI input port")
                    pass  # LOG: placeholder
