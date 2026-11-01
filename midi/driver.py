import importlib
import logging
import queue
import sys
import threading
import time
from collections import defaultdict, deque
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Protocol

import rtmidi

from midi.config import ConfigStore
from midi.constants import (
    DEFAULT_OCTAVE_INTERVAL,
    MAX_MIDI_NOTE,
    MIDI_CHANNELS,
    MIN_MIDI_NOTE,
    NOTE_OFF,
    NOTE_ON,
    STATUS_CHANNEL_MASK,
    STATUS_COMMAND_MASK,
)
from midi.device import MidiDevice, MidiDeviceInfo
from midi.exceptions import (
    ConfigurationError,
    DeviceConnectionError,
    InvalidChannelAssignment,
    MissingDeviceError,
)
from midi.router import MidiRouter

logger = logging.getLogger(__name__)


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


class MidiDriver:
    def __init__(
        self,
        config_path: str | Path | None = "midi_config.json",
        *,
        virtual_port_name: str = "ORGANizer",
        octave_interval: int = DEFAULT_OCTAVE_INTERVAL,
        channel_mapping_strategy: ChannelMappingStrategy | None = None,
        rtmidi_module: Any = None,
        native_midi_module: Any = None,
    ) -> None:
        if (
            not isinstance(octave_interval, int)
            or isinstance(octave_interval, bool)
            or not 1 <= octave_interval <= MAX_MIDI_NOTE
        ):
            raise ValueError("Octave interval must be between 1 and 127 semitones")
        self.config = ConfigStore(config_path)
        self.virtual_port_name = virtual_port_name
        self._octave_interval = octave_interval
        self._default_octave_interval = octave_interval
        self._rtmidi = rtmidi_module or rtmidi
        self._allow_rtmidi_virtual_fallback = (
            rtmidi_module is not None or sys.platform != "win32"
        )
        self._native_midi = native_midi_module
        self._native_midi_import_error: str | None = None
        if self._native_midi is None and rtmidi_module is None:
            try:
                self._native_midi = importlib.import_module("organizer_midi_native")
            except ModuleNotFoundError as exc:
                if exc.name != "organizer_midi_native":
                    self._native_midi_import_error = str(exc)
                    logger.warning(
                        "Could not load the native MIDI backend: %s", exc
                    )
            except (ImportError, OSError) as exc:
                self._native_midi_import_error = str(exc)
                logger.warning("Could not load the native MIDI backend: %s", exc)
        self.channel_mapping_strategy = (
            channel_mapping_strategy
            if channel_mapping_strategy is not None
            else AssignedChannelMapping()
        )
        self._lock = threading.RLock()
        self._custom_channel_mapping = channel_mapping_strategy is not None
        self._devices: dict[str, MidiDevice] = {}
        self._channels: dict[str, int] = {}
        self._preferences: dict[str, dict[str, Any]] = {}
        self._couple_up: dict[str, bool] = {}
        self._couple_down: dict[str, bool] = {}
        self._last_physical_channel: dict[str, int] = {}
        self._active_notes: dict[tuple[str, int, int], deque[list[int]]] = defaultdict(
            deque
        )
        self._virtual_input: Any = None
        self._virtual_output: Any = None
        self._native_backend: Any = None
        self._virtual_midi_error: str | None = self._native_midi_import_error
        self._virtual_input_available = False
        self._virtual_output_available = False
        self._virtual_backend_name: str | None = None
        self._external_messages: queue.Queue[list[int]] = queue.Queue()
        self._stop_event = threading.Event()
        self._worker: threading.Thread | None = None
        self.connection_errors: dict[str, DeviceConnectionError] = {}
        self.configuration_error: ConfigurationError | None = None
        self._config_load_failed = False

        try:
            data = self.config.load()
            self._load_configuration(data)
        except (ConfigurationError, ValueError, TypeError) as exc:
            self.configuration_error = (
                exc if isinstance(exc, ConfigurationError) else ConfigurationError(str(exc))
            )
            self._config_load_failed = True
            self._reset_loaded_configuration()
            logger.warning("%s", self.configuration_error)

        self.router = MidiRouter(
            sender=self._send_routed_message,
            on_change=self._save_configuration,
            device_validator=lambda device_id: device_id in self._devices,
            midi_through=bool(getattr(self, "_loaded_midi_through", False)),
        )
        if not self._config_load_failed:
            try:
                self.router.load_routes(getattr(self, "_loaded_routes", []))
            except Exception as exc:
                self.configuration_error = ConfigurationError(
                    f"Could not restore MIDI routes: {exc}"
                )
                self._config_load_failed = True
                self._reset_loaded_configuration()
                self.router.set_midi_through(False)
                self.router.load_routes([])
                logger.warning("%s", self.configuration_error)

    @property
    def running(self) -> bool:
        return self._worker is not None and self._worker.is_alive()

    @property
    def devices(self) -> tuple[MidiDevice, ...]:
        with self._lock:
            return tuple(self._devices.values())

    @property
    def assignments(self) -> dict[str, int]:
        with self._lock:
            return self._channels.copy()

    @property
    def reserved_channels(self) -> dict[str, int]:
        with self._lock:
            return {
                device_id: settings["channel"]
                for device_id, settings in self._preferences.items()
                if isinstance(settings.get("channel"), int)
                and not isinstance(settings.get("channel"), bool)
            }

    @property
    def octave_interval(self) -> int:
        return self._octave_interval

    @property
    def virtual_midi_error(self) -> str | None:
        return self._virtual_midi_error

    @property
    def virtual_input_available(self) -> bool:
        return self._virtual_input_available

    @property
    def virtual_output_available(self) -> bool:
        return self._virtual_output_available

    @property
    def virtual_midi_status(self) -> dict[str, Any]:
        backend = self._native_backend
        if backend is not None:
            status = backend.status
            return {
                "backend": status.backend,
                "initialized": status.initialized,
                "running": status.running,
                "input_available": status.input_available,
                "output_available": status.output_available,
                "errors": list(status.errors),
                "limitations": list(status.limitations),
            }
        return {
            "backend": self._virtual_backend_name,
            "initialized": (
                self._virtual_input_available or self._virtual_output_available
            ),
            "running": (
                self._worker is not None
                and self._worker.is_alive()
                and (self._virtual_input_available or self._virtual_output_available)
            ),
            "input_available": self._virtual_input_available,
            "output_available": self._virtual_output_available,
            "errors": [self._virtual_midi_error]
            if self._virtual_midi_error
            else [],
            "limitations": [],
        }

    def available_devices(self) -> list[MidiDeviceInfo]:
        virtual_input_names = {
            f"{self.virtual_port_name} Input",
            "ORGANizer Input",
        }
        virtual_output_names = {
            f"{self.virtual_port_name} Output",
            "ORGANizer Output",
        }
        return [
            item
            for item in MidiDevice.available_devices(self._rtmidi)
            if not any(
                self._is_virtual_endpoint_name(item.input_name, name)
                for name in virtual_input_names
            )
            and not any(
                self._is_virtual_endpoint_name(item.output_name, name)
                for name in virtual_output_names
            )
        ]

    @staticmethod
    def _is_virtual_endpoint_name(name: str | None, expected: str) -> bool:
        return name is not None and (
            name == expected
            or name.endswith(f": {expected}")
            or name.endswith(f":{expected}")
        )

    def set_octave_interval(self, interval: int) -> None:
        if (
            not isinstance(interval, int)
            or isinstance(interval, bool)
            or not 1 <= interval <= MAX_MIDI_NOTE
        ):
            raise ValueError("Octave interval must be between 1 and 127 semitones")
        with self._lock:
            if interval == self._octave_interval:
                return
            self._octave_interval = interval
            self._save_configuration()

    def _load_configuration(self, data: dict[str, Any]) -> None:
        configured_interval = data.get("octave_interval", self.octave_interval)
        if (
            not isinstance(configured_interval, int)
            or isinstance(configured_interval, bool)
            or not 1 <= configured_interval <= MAX_MIDI_NOTE
        ):
            raise ConfigurationError("Invalid configured octave interval")
        midi_through = data.get("midi_through", False)
        if not isinstance(midi_through, bool):
            raise ConfigurationError("Invalid MIDI-Through setting")
        configured_mapping = data.get("channel_mapping", "AssignedChannelMapping")
        if not isinstance(configured_mapping, str):
            raise ConfigurationError("Invalid channel mapping setting")
        default_mapping = type(self.channel_mapping_strategy).__name__
        if not self._custom_channel_mapping and configured_mapping != default_mapping:
            raise ConfigurationError(
                "The saved channel mapping requires an application-supplied strategy"
            )
        for route in data.get("routes", []):
            if (
                not isinstance(route, dict)
                or not isinstance(route.get("source"), str)
                or not isinstance(route.get("destination"), str)
                or (
                    "enabled" in route
                    and not isinstance(route["enabled"], bool)
                )
                or (
                    "bidirectional" in route
                    and not isinstance(route["bidirectional"], bool)
                )
            ):
                raise ConfigurationError("Invalid persisted MIDI route")
        self._octave_interval = configured_interval
        devices = data.get("devices", {})
        for device_id, settings in devices.items():
            if not isinstance(device_id, str) or not isinstance(settings, dict):
                raise ConfigurationError("Invalid persisted MIDI device settings")
            if "name" in settings and not isinstance(settings["name"], str):
                raise ConfigurationError(
                    f"Invalid device name for '{device_id}'"
                )
            if any(
                key in settings and not isinstance(settings[key], bool)
                for key in ("couple_up", "couple_down")
            ):
                raise ConfigurationError(
                    f"Invalid coupling setting for device '{device_id}'"
                )
            channel = settings.get("channel")
            if channel is not None and (
                not isinstance(channel, int) or isinstance(channel, bool) or not 1 <= channel <= MIDI_CHANNELS
            ):
                raise ConfigurationError(
                    f"Invalid channel assignment for device '{device_id}'"
                )
            self._preferences[device_id] = settings.copy()
            self._couple_up[device_id] = bool(settings.get("couple_up", False))
            self._couple_down[device_id] = bool(settings.get("couple_down", False))
            physical_channel = settings.get("last_physical_channel")
            if physical_channel is not None and (
                not isinstance(physical_channel, int)
                or isinstance(physical_channel, bool)
                or not 0 <= physical_channel < MIDI_CHANNELS
            ):
                raise ConfigurationError(
                    f"Invalid physical channel for device '{device_id}'"
                )
            if physical_channel is not None:
                self._last_physical_channel[device_id] = physical_channel
        self._loaded_midi_through = midi_through
        routes = data.get("routes", [])
        self._loaded_routes = routes

    def register_device(
        self, device: MidiDevice, channel: int | None = None
    ) -> None:
        with self._lock:
            device_id = device.device_id
            if device_id in self._devices:
                if self._devices[device_id] is device:
                    return
                raise InvalidChannelAssignment(
                    f"Device identifier '{device_id}' is already registered"
                )
            if self._rtmidi is not rtmidi:
                device._rtmidi = self._rtmidi
            settings_id = device_id
            settings = self._preferences.get(device_id)
            if settings is None:
                matching_settings = next(
                    (
                        (key, item)
                        for key, item in self._preferences.items()
                        if item.get("name") == device.name
                    ),
                    None,
                )
                if matching_settings is None:
                    settings = {}
                else:
                    settings_id, settings = matching_settings
            assigned_channel = channel
            if assigned_channel is None:
                configured_channel = settings.get("channel")
                if isinstance(configured_channel, int):
                    assigned_channel = configured_channel
                else:
                    occupied = set(self._channels.values())
                    occupied.update(
                        item["channel"]
                        for reserved_id, item in self._preferences.items()
                        if reserved_id not in (device_id, settings_id)
                        and isinstance(item.get("channel"), int)
                    )
                    available_channel = next(
                        (
                            candidate
                            for candidate in range(1, MIDI_CHANNELS + 1)
                            if candidate not in occupied
                        ),
                        None,
                    )
                    if available_channel is None:
                        raise InvalidChannelAssignment(
                            "All 16 logical MIDI channels are assigned or reserved"
                        )
                    assigned_channel = available_channel
            self._validate_channel(assigned_channel)
            if assigned_channel in self._channels.values():
                raise InvalidChannelAssignment(
                    f"Logical MIDI channel {assigned_channel} is already assigned"
                )
            if any(
                reserved_id != device_id
                and reserved_id != settings_id
                and item.get("channel") == assigned_channel
                for reserved_id, item in self._preferences.items()
            ):
                raise InvalidChannelAssignment(
                    f"Logical MIDI channel {assigned_channel} is reserved for "
                    "another configured device"
                )
            if self.running:
                try:
                    device.connect()
                except DeviceConnectionError as exc:
                    self.connection_errors[device_id] = exc
                    raise
            self._devices[device_id] = device
            self._channels[device_id] = assigned_channel
            if settings_id != device_id:
                self._preferences.pop(settings_id, None)
            self._preferences[device_id] = settings.copy()
            self._preferences[device_id].update(
                name=device.name, channel=assigned_channel
            )
            self._couple_up.setdefault(
                device_id, bool(settings.get("couple_up", False))
            )
            self._couple_down.setdefault(
                device_id, bool(settings.get("couple_down", False))
            )
            if settings.get("last_physical_channel") is not None:
                self._last_physical_channel[device_id] = settings[
                    "last_physical_channel"
                ]
            self.connection_errors.pop(device_id, None)
            self._save_configuration()

    def unregister_device(
        self, device: MidiDevice | str, *, disconnect: bool = True
    ) -> None:
        with self._lock:
            device_id = self._device_id(device)
            registered = self._devices.pop(device_id, None)
            if registered is None:
                raise MissingDeviceError(f"MIDI device '{device_id}' is not registered")
            self._channels.pop(device_id, None)
            self.connection_errors.pop(device_id, None)
            if disconnect:
                registered.disconnect()
            self._save_configuration()

    def assign_channel(self, device: MidiDevice | str, channel: int) -> None:
        with self._lock:
            device_id = self._require_device(device)
            self._validate_channel(channel)
            occupied_by = next(
                (
                    other_id
                    for other_id, other_channel in self._channels.items()
                    if other_channel == channel and other_id != device_id
                ),
                None,
            )
            if occupied_by is not None:
                raise InvalidChannelAssignment(
                    f"Logical MIDI channel {channel} is already assigned; "
                    "use swap_channels to exchange channels"
                )
            self._channels[device_id] = channel
            self._preferences[device_id]["channel"] = channel
            self._save_configuration()

    def swap_channels(
        self, first: MidiDevice | str, second: MidiDevice | str
    ) -> None:
        with self._lock:
            first_id = self._require_device(first)
            second_id = self._require_device(second)
            if first_id == second_id:
                return
            self._channels[first_id], self._channels[second_id] = (
                self._channels[second_id],
                self._channels[first_id],
            )
            self._preferences[first_id]["channel"] = self._channels[first_id]
            self._preferences[second_id]["channel"] = self._channels[second_id]
            self._save_configuration()

    def set_couple_up(self, device: MidiDevice | str, enabled: bool) -> None:
        self._set_coupling(device, "up", enabled)

    def set_couple_down(self, device: MidiDevice | str, enabled: bool) -> None:
        self._set_coupling(device, "down", enabled)

    def set_midi_through(self, enabled: bool) -> None:
        self.router.set_midi_through(enabled)

    def start(self) -> None:
        with self._lock:
            if self.running:
                return
            self._virtual_midi_error = self._native_midi_import_error
            self._virtual_input_available = False
            self._virtual_output_available = False
            self._virtual_backend_name = None
            if self._native_midi is not None:
                self._start_native_backend()
            elif self._allow_rtmidi_virtual_fallback:
                self._start_rtmidi_virtual_ports()
            else:
                self._virtual_midi_error = (
                    self._native_midi_import_error
                    or "The native MIDI extension is required for virtual MIDI on "
                    "Windows; no WinMM virtual-port fallback is available."
                )
                logger.warning("%s", self._virtual_midi_error)

            for device_id, device in self._devices.items():
                try:
                    device.connect()
                    self.connection_errors.pop(device_id, None)
                except DeviceConnectionError as exc:
                    self.connection_errors[device_id] = exc
                    logger.warning("%s", exc)
            self._stop_event.clear()
            self._worker = threading.Thread(
                target=self._process_messages,
                name="MidiDriver",
                daemon=True,
            )
            self._worker.start()

    def stop(self) -> None:
        worker = self._worker
        if worker is None:
            return
        self._stop_event.set()
        worker.join()
        native_backend = self._native_backend
        if native_backend is not None:
            try:
                native_backend.stop()
            except Exception as exc:
                self._virtual_midi_error = (
                    f"{self._virtual_midi_error}; {exc}"
                    if self._virtual_midi_error
                    else str(exc)
                )
                logger.exception("Could not stop the native MIDI backend")
        with self._lock:
            self._worker = None
            self._native_backend = None
            MidiDevice._close_port(self._virtual_input, cancel_callback=True)
            MidiDevice._close_port(self._virtual_output)
            self._virtual_input = None
            self._virtual_output = None
            self._virtual_input_available = False
            self._virtual_output_available = False
            for device in self._devices.values():
                device.disconnect()

    def process_device_message(
        self, device: MidiDevice | str, message: Iterable[int]
    ) -> None:
        with self._lock:
            device_id = self._require_device(device)
            packet = self._normalize_message(message)
            if not packet:
                return
            logical_message = self._map_to_logical(device_id, packet)
            for coupled_message in self._couple_message(device_id, packet):
                mapped = self._map_to_logical(device_id, coupled_message)
                self._send_virtual_message(mapped)
            self.router.process_message(device_id, logical_message)

    def process_external_message(self, message: Iterable[int]) -> None:
        with self._lock:
            packet = self._normalize_message(message)
            if not packet:
                return
            status = packet[0]
            if status < 0x80 or status >= 0xF0:
                for device_id, device in self._devices.items():
                    if device.connected:
                        device.send_message(
                            self._map_to_physical(device_id, packet, None)
                        )
                return
            logical_channel = (status & STATUS_CHANNEL_MASK) + 1
            device_id = next(
                (
                    key
                    for key, channel in self._channels.items()
                    if channel == logical_channel
                ),
                None,
            )
            if device_id is None:
                logger.warning(
                    "Ignoring MIDI message for unassigned logical channel %s",
                    logical_channel,
                )
                return
            device = self._devices[device_id]
            if device.connected:
                device.send_message(
                    self._map_to_physical(device_id, packet, logical_channel - 1)
                )

    def _process_messages(self) -> None:
        while not self._stop_event.is_set():
            processed = False
            with self._lock:
                devices = tuple(self._devices.values())
            for device in devices:
                message = device._get_driver_message()
                while message is not None:
                    processed = True
                    try:
                        self.process_device_message(device, message)
                    except (DeviceConnectionError, MissingDeviceError):
                        logger.exception("Could not process MIDI input from %s", device)
                    except Exception:
                        logger.exception("Unexpected error processing MIDI input")
                    message = device._get_driver_message()
            while True:
                try:
                    message = self._external_messages.get_nowait()
                except queue.Empty:
                    break
                processed = True
                try:
                    self.process_external_message(message)
                except DeviceConnectionError:
                    logger.exception("Could not send external MIDI message")
                except Exception:
                    logger.exception("Unexpected error processing external MIDI input")
            if self._native_backend is not None:
                try:
                    for message, _timestamp in self._native_backend.receive():
                        self.process_external_message(message)
                        processed = True
                except Exception:
                    logger.exception("Could not receive MIDI from native backend")
            if not processed:
                time.sleep(0.005)

    def _start_native_backend(self) -> None:
        self._virtual_backend_name = "Windows MIDI Services / native MIDI"
        try:
            self._native_backend = self._native_midi.create_backend()
            self._native_backend.start()
            status = self._native_backend.status
            self._virtual_backend_name = status.backend
            self._virtual_input_available = status.input_available
            self._virtual_output_available = status.output_available
            if status.errors:
                self._virtual_midi_error = "; ".join(status.errors)
            if not (status.input_available or status.output_available):
                if self._virtual_midi_error is None:
                    self._virtual_midi_error = (
                        "The native MIDI backend did not create either virtual "
                        "endpoint."
                    )
        except Exception as exc:
            self._virtual_midi_error = str(exc)
            if self._native_backend is not None:
                status = self._native_backend.status
                self._virtual_backend_name = status.backend
                self._virtual_input_available = status.input_available
                self._virtual_output_available = status.output_available
                if status.errors:
                    self._virtual_midi_error = "; ".join(status.errors)
            logger.warning("Native virtual MIDI endpoints are unavailable: %s", exc)

    def _start_rtmidi_virtual_ports(self) -> None:
        virtual_input = None
        virtual_output = None
        try:
            virtual_output = self._rtmidi.MidiOut()
            virtual_output.open_virtual_port(f"{self.virtual_port_name} Output")
            virtual_input = self._rtmidi.MidiIn()
            ignore_types = getattr(virtual_input, "ignore_types", None)
            if ignore_types is not None:
                ignore_types(sysex=False, timing=False, sensing=False)
            virtual_input.open_virtual_port(f"{self.virtual_port_name} Input")
            virtual_input.set_callback(self._handle_external_callback)
        except Exception as exc:
            MidiDevice._close_port(virtual_input, cancel_callback=True)
            MidiDevice._close_port(virtual_output)
            self._virtual_midi_error = (
                "The active RtMidi backend could not create virtual MIDI ports: "
                f"{exc}"
            )
            logger.warning("%s", self._virtual_midi_error)
            return

        self._virtual_input = virtual_input
        self._virtual_output = virtual_output
        self._virtual_backend_name = "RtMidi"
        self._virtual_input_available = True
        self._virtual_output_available = True
        self._virtual_midi_error = None

    def _handle_external_callback(self, event: Any, timestamp: float = 0.0) -> None:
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
            logger.warning("Ignoring malformed MIDI input on virtual input port")
            return
        if packet:
            self._external_messages.put(packet)

    def _send_routed_message(self, device_id: str, message: list[int]) -> None:
        with self._lock:
            device = self._devices.get(device_id)
            if device is None or not device.connected:
                return
            physical_message = self._map_to_physical(device_id, message, None)
            device.send_message(physical_message)

    def _map_to_logical(self, device_id: str, message: list[int]) -> list[int]:
        packet = message.copy()
        status = packet[0]
        if 0x80 <= status < 0xF0:
            physical_channel = status & STATUS_CHANNEL_MASK
            self._last_physical_channel[device_id] = physical_channel
            self._preferences[device_id]["last_physical_channel"] = physical_channel
            logical = self.channel_mapping_strategy.to_logical_channel(
                device_id, physical_channel, self._channels[device_id]
            )
            self._validate_internal_channel(logical)
            packet[0] = (status & STATUS_COMMAND_MASK) | logical
        return packet

    def _map_to_physical(
        self,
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
            physical = self.channel_mapping_strategy.to_physical_channel(
                device_id,
                channel,
                self._channels[device_id],
                self._last_physical_channel.get(device_id),
            )
            self._validate_internal_channel(physical)
            packet[0] = (status & STATUS_COMMAND_MASK) | physical
        return packet

    def _couple_message(self, device_id: str, message: list[int]) -> list[list[int]]:
        status = message[0]
        if not 0x80 <= status < 0xF0:
            return [message.copy()]
        command = status & STATUS_COMMAND_MASK
        if command not in (NOTE_ON, NOTE_OFF) or len(message) < 3:
            return [message.copy()]

        note = message[1]
        velocity = message[2]
        is_note_on = command == NOTE_ON and velocity > 0
        note_key = (device_id, status & STATUS_CHANNEL_MASK, note)
        if is_note_on:
            extra_notes = self._coupled_notes(device_id, note)
            self._active_notes[note_key].append(extra_notes)
        else:
            matching_notes = self._active_notes.get(note_key)
            extra_notes = matching_notes.popleft() if matching_notes else []
            if matching_notes is not None and not matching_notes:
                self._active_notes.pop(note_key, None)

        lower_notes = [value for value in extra_notes if value < note]
        higher_notes = [value for value in extra_notes if value > note]
        messages = []
        for transformed_note in lower_notes:
            transformed = message.copy()
            transformed[1] = transformed_note
            messages.append(transformed)
        messages.append(message.copy())
        for transformed_note in higher_notes:
            transformed = message.copy()
            transformed[1] = transformed_note
            messages.append(transformed)
        return messages

    def _coupled_notes(self, device_id: str, note: int) -> list[int]:
        transformed: list[int] = []
        if self._couple_down.get(device_id, False):
            lower = note - self.octave_interval
            if MIN_MIDI_NOTE <= lower <= MAX_MIDI_NOTE and lower != note:
                transformed.append(lower)
        if self._couple_up.get(device_id, False):
            higher = note + self.octave_interval
            if MIN_MIDI_NOTE <= higher <= MAX_MIDI_NOTE and higher != note:
                transformed.append(higher)
        return transformed

    def _set_coupling(
        self, device: MidiDevice | str, direction: str, enabled: bool
    ) -> None:
        with self._lock:
            device_id = self._require_device(device)
            target = self._couple_up if direction == "up" else self._couple_down
            enabled = bool(enabled)
            if target.get(device_id, False) == enabled:
                return
            target[device_id] = enabled
            self._preferences[device_id][f"couple_{direction}"] = enabled
            self._save_configuration()

    def _send_virtual_message(self, message: list[int]) -> None:
        if self._native_backend is not None:
            if self._virtual_output_available:
                self._native_backend.send(bytes(message))
        elif self._virtual_output is not None:
            self._virtual_output.send_message(message)

    def _save_configuration(self) -> None:
        with self._lock:
            if self._config_load_failed:
                logger.warning(
                    "MIDI configuration was not saved because the existing file "
                    "could not be loaded: %s",
                    self.configuration_error,
                )
                return
            for device_id, device in self._devices.items():
                settings = self._preferences.setdefault(device_id, {})
                settings.update(
                    name=device.name,
                    channel=self._channels[device_id],
                    couple_up=self._couple_up.get(device_id, False),
                    couple_down=self._couple_down.get(device_id, False),
                )
                if device_id in self._last_physical_channel:
                    settings["last_physical_channel"] = self._last_physical_channel[
                        device_id
                    ]
            data = {
                "version": 1,
                "devices": self._preferences,
                "routes": self.router.to_config(),
                "midi_through": self.router.midi_through,
                "octave_interval": self.octave_interval,
                "channel_mapping": getattr(
                    self.channel_mapping_strategy,
                    "name",
                    type(self.channel_mapping_strategy).__name__,
                ),
            }
            self.config.save(data)

    def _reset_loaded_configuration(self) -> None:
        self._preferences.clear()
        self._couple_up.clear()
        self._couple_down.clear()
        self._last_physical_channel.clear()
        self._octave_interval = self._default_octave_interval
        self._loaded_midi_through = False
        self._loaded_routes = []

    def _require_device(self, device: MidiDevice | str) -> str:
        device_id = self._device_id(device)
        if device_id not in self._devices:
            raise MissingDeviceError(f"MIDI device '{device_id}' is not registered")
        return device_id

    @staticmethod
    def _device_id(device: MidiDevice | str) -> str:
        return device.device_id if isinstance(device, MidiDevice) else device

    @staticmethod
    def _validate_channel(channel: int) -> None:
        if not isinstance(channel, int) or isinstance(channel, bool) or not 1 <= channel <= MIDI_CHANNELS:
            raise InvalidChannelAssignment(
                "Logical MIDI channel must be a whole number from 1 to 16"
            )

    @staticmethod
    def _validate_internal_channel(channel: int) -> None:
        if not isinstance(channel, int) or isinstance(channel, bool) or not 0 <= channel < MIDI_CHANNELS:
            raise InvalidChannelAssignment(
                "Channel mapping strategy must return a channel from 0 to 15"
            )

    @staticmethod
    def _normalize_message(message: Iterable[int]) -> list[int]:
        try:
            packet = [int(value) for value in message]
        except (TypeError, ValueError) as exc:
            raise ValueError("MIDI messages must contain integer bytes") from exc
        if any(value < 0 or value > 255 for value in packet):
            raise ValueError("MIDI message bytes must be in the range 0-255")
        return packet
