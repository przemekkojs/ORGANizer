import logging
import queue
import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable, Iterable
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
from midi.traffic import log_rx, log_tx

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
        self.channel_mapping_strategy = (
            channel_mapping_strategy
            if channel_mapping_strategy is not None
            else AssignedChannelMapping()
        )
        self._lock = threading.RLock()
        self._virtual_output_lock = threading.Lock()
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
        self._channel_couplers: list[tuple[str, str, int]] | None = None
        self._active_coupler_notes: dict[
            tuple[str, int, int], deque[list[tuple[str, int]]]
        ] = defaultdict(deque)
        self._virtual_input: Any = None
        self._virtual_output: Any = None
        self._virtual_midi_error: str | None = None
        self._virtual_input_available = False
        self._virtual_output_available = False
        self._virtual_backend_name: str | None = None
        self._external_messages: queue.Queue[list[int]] = queue.Queue()
        self._external_message_listeners: list[Callable[[list[int]], None]] = []
        self._external_listener_lock = threading.Lock()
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
            mirror_midi=bool(getattr(self, "_loaded_mirror_midi", True)),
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
            self.virtual_port_name,
            f"{self.virtual_port_name} Input",
            "ORGANizer Input",
        }
        virtual_output_names = {
            self.virtual_port_name,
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
        return name is not None and expected in name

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
            settings = settings.copy()
            legacy_input = settings.get("input_port")
            legacy_output = settings.get("output_port")
            if "input_name" not in settings and isinstance(legacy_input, str):
                settings["input_name"] = legacy_input
            if "output_name" not in settings and isinstance(legacy_output, str):
                settings["output_name"] = legacy_output
            legacy_port = settings.get(
                "port_name", settings.get("port_id", settings.get("port"))
            )
            if isinstance(legacy_port, str):
                direction = settings.get("direction")
                if direction == "input" and "input_name" not in settings:
                    settings["input_name"] = legacy_port
                elif direction == "output" and "output_name" not in settings:
                    settings["output_name"] = legacy_port
                else:
                    settings["legacy_port_name"] = legacy_port
                    logger.warning(
                        "Legacy MIDI endpoint '%s' for '%s' has no direction; "
                        "leaving it unassigned.",
                        legacy_port,
                        device_id,
                    )
            if (
                "input_name" not in settings
                and "output_name" not in settings
                and any(
                    isinstance(settings.get(key), int)
                    and not isinstance(settings.get(key), bool)
                    for key in ("input_port", "output_port", "port")
                )
            ):
                logger.warning(
                    "Legacy MIDI device '%s' stores runtime port indices only; "
                    "endpoint assignments were left unconfigured.",
                    device_id,
                )
            settings.pop("input_port", None)
            settings.pop("output_port", None)
            settings.pop("port", None)
            settings.pop("port_name", None)
            settings.pop("port_id", None)
            settings.pop("direction", None)
            if "name" in settings and not isinstance(settings["name"], str):
                raise ConfigurationError(
                    f"Invalid device name for '{device_id}'"
                )
            for key in ("input_name", "output_name", "input_id", "output_id"):
                if key in settings and settings[key] is not None and not isinstance(
                    settings[key], str
                ):
                    raise ConfigurationError(
                        f"Invalid {key} for MIDI device '{device_id}'"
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
        mirror_midi = data.get("mirror_midi", True)
        if not isinstance(mirror_midi, bool):
            raise ConfigurationError("Invalid mirror MIDI setting")
        self._loaded_mirror_midi = mirror_midi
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
            if settings_id == device_id and any(
                key in settings
                for key in ("input_name", "output_name", "input_id", "output_id")
            ):
                device.update_info(
                    MidiDeviceInfo(
                        device_id=device_id,
                        name=str(settings.get("name", device.name)),
                        input_name=settings.get("input_name"),
                        output_name=settings.get("output_name"),
                        input_port=None,
                        output_port=None,
                        input_id=settings.get("input_id"),
                        output_id=settings.get("output_id"),
                    ),
                    reconnect=False,
                )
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
            should_connect = self.running
        if should_connect:
            try:
                device.connect()
            except DeviceConnectionError as exc:
                with self._lock:
                    self.connection_errors[device_id] = exc
                raise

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
            self._save_configuration()
        if disconnect:
            registered.disconnect()

    def save_device_endpoint_assignment(
        self,
        device_id: str,
        *,
        input_name: str | None,
        output_name: str | None,
        input_id: str | None,
        output_id: str | None,
    ) -> None:
        for value in (input_name, output_name, input_id, output_id):
            if value is not None and not isinstance(value, str):
                raise ValueError("MIDI endpoint names and identifiers must be strings")
        with self._lock:
            settings = self._preferences.setdefault(device_id, {})
            settings.update(
                input_name=input_name,
                output_name=output_name,
                input_id=input_id,
                output_id=output_id,
            )
            self._save_configuration()

    def clear_channel_reservation(self, device: MidiDevice | str) -> None:
        with self._lock:
            device_id = self._device_id(device)
            if device_id in self._channels:
                raise InvalidChannelAssignment(
                    f"MIDI device '{device_id}' is still registered"
                )
            settings = self._preferences.get(device_id)
            if settings is None or "channel" not in settings:
                return
            settings.pop("channel")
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

    def set_channel_couplers(
        self, couplers: Iterable[tuple[str, str, int]]
    ) -> None:
        """Set virtual routes as (output device, input device, semitone shift)."""
        normalized: list[tuple[str, str, int]] = []
        seen: set[tuple[str, str, int]] = set()
        with self._lock:
            for output_id, input_id, octave_shift in couplers:
                self._require_device(output_id)
                self._require_device(input_id)
                if (
                    not isinstance(octave_shift, int)
                    or isinstance(octave_shift, bool)
                    or not -MAX_MIDI_NOTE <= octave_shift <= MAX_MIDI_NOTE
                ):
                    raise ValueError("Coupler octave shift must be between -127 and 127")
                route = (output_id, input_id, octave_shift)
                if route not in seen:
                    normalized.append(route)
                    seen.add(route)
            self._channel_couplers = normalized

    def set_midi_through(self, enabled: bool) -> None:
        self.router.set_midi_through(enabled)

    def start(self) -> None:
        with self._lock:
            if self.running:
                return
            self._virtual_midi_error = None
            self._virtual_input_available = False
            self._virtual_output_available = False
            self._virtual_backend_name = None
            devices = tuple(self._devices.items())
            self._stop_event.clear()
        self._connect_loopmidi_port()
        for device_id, device in devices:
            try:
                device.connect()
                self.connection_errors.pop(device_id, None)
            except DeviceConnectionError as exc:
                with self._lock:
                    self.connection_errors[device_id] = exc
                logger.warning("%s", exc)
        worker = threading.Thread(
            target=self._process_messages,
            name="MidiDriver",
            daemon=True,
        )
        with self._lock:
            self._worker = worker
        worker.start()

    def stop(self) -> None:
        with self._lock:
            worker = self._worker
        if worker is None:
            return
        self._stop_event.set()
        worker.join()
        with self._lock:
            self._worker = None
            virtual_input = self._virtual_input
            self._virtual_input = None
            self._virtual_input_available = False
            self._virtual_output_available = False
            devices = tuple(self._devices.values())
        with self._virtual_output_lock:
            virtual_output = self._virtual_output
            self._virtual_output = None
        MidiDevice._close_port(virtual_input, cancel_callback=True)
        MidiDevice._close_port(virtual_output)
        for device in devices:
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
            virtual_messages: list[list[int]] = []
            if self._channel_couplers is None:
                for coupled_message in self._couple_message(device_id, packet):
                    mapped = self._map_to_logical(device_id, coupled_message)
                    virtual_messages.append(mapped)
            else:
                virtual_messages.extend(
                    self._channel_couple_messages(device_id, packet)
                )
        for virtual_message in virtual_messages:
            self._send_virtual_message(virtual_message)
        self.router.process_message(device_id, logical_message)

    def process_external_message(self, message: Iterable[int]) -> None:
        packet = self._normalize_message(message)
        if not packet:
            return
        status = packet[0]
        if status < 0x80 or status >= 0xF0:
            with self._lock:
                destinations = [
                    (
                        device,
                        self._map_to_physical(device_id, packet, None),
                    )
                    for device_id, device in self._devices.items()
                ]
            for device, physical_message in destinations:
                if device.output_connected:
                    device.send_message(physical_message)
            return
        with self._lock:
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
            physical_message = self._map_to_physical(
                device_id, packet, logical_channel - 1
            )
        if device.output_connected:
            device.send_message(physical_message)

    def add_external_message_listener(
        self, listener: Callable[[list[int]], None]
    ) -> Callable[[], None]:
        with self._external_listener_lock:
            self._external_message_listeners.append(listener)

        def remove_listener() -> None:
            with self._external_listener_lock:
                if listener in self._external_message_listeners:
                    self._external_message_listeners.remove(listener)

        return remove_listener

    def send_virtual_message(self, message: Iterable[int]) -> None:
        packet = self._normalize_message(message)
        if not packet:
            return
        self._send_virtual_message(packet)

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
                    with self._external_listener_lock:
                        listeners = tuple(self._external_message_listeners)
                    for listener in listeners:
                        try:
                            listener(message.copy())
                        except Exception:
                            logger.exception("External MIDI message listener failed")
                    self.process_external_message(message)
                except DeviceConnectionError:
                    logger.exception("Could not send external MIDI message")
                except Exception:
                    logger.exception("Unexpected error processing external MIDI input")
            if not processed:
                time.sleep(0.005)

    def _connect_loopmidi_port(self) -> None:
        virtual_input = None
        virtual_output = None
        
        try:
            virtual_output = self._rtmidi.MidiOut()
            output_index = self._find_virtual_port(virtual_output.get_ports(), direction="output")
            virtual_output.open_port(output_index)
            virtual_input = self._rtmidi.MidiIn()
            ignore_types = getattr(virtual_input, "ignore_types", None)
            
            if ignore_types is not None:
                ignore_types(sysex=False, timing=False)
                
            input_index = self._find_virtual_port(virtual_input.get_ports(), direction="input")
            virtual_input.open_port(input_index)
            virtual_input.set_callback(self._handle_external_callback)
            
        except Exception as exc:
            MidiDevice._close_port(virtual_input, cancel_callback=True)
            MidiDevice._close_port(virtual_output)
            self._virtual_midi_error = (
                f"Could not connect to loopMIDI port '{self.virtual_port_name}': "
                f"{exc}"
            )
            
            logger.warning("%s", self._virtual_midi_error)
            return

        self._virtual_input = virtual_input
        self._virtual_output = virtual_output
        self._virtual_backend_name = "loopMIDI"
        self._virtual_input_available = True
        self._virtual_output_available = True
        self._virtual_midi_error = None

    def _find_virtual_port(self, ports: list[str], *, direction: str) -> int:
        for index, name in enumerate(ports):
            if self._is_virtual_endpoint_name(name, self.virtual_port_name):
                return index
        raise DeviceConnectionError(f"loopMIDI {direction} port '{self.virtual_port_name}' is unavailable")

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
            log_rx(self._virtual_endpoint_label(), "ORGANizer", packet)

    def _send_routed_message(self, device_id: str, message: list[int]) -> None:
        with self._lock:
            device = self._devices.get(device_id)
            if device is None:
                return
            physical_message = self._map_to_physical(device_id, message, None)
        if not device.output_connected:
            return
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

    def _channel_couple_messages(
        self, device_id: str, message: list[int]
    ) -> list[list[int]]:
        routes = [
            (output_id, octave_shift)
            for output_id, input_id, octave_shift in self._channel_couplers or ()
            if input_id == device_id
        ]
        status = message[0]
        command = status & STATUS_COMMAND_MASK
        is_note = (
            0x80 <= status < 0xF0
            and command in (NOTE_ON, NOTE_OFF)
            and len(message) >= 3
        )
        is_note_on = is_note and command == NOTE_ON and message[2] > 0
        note_key = (device_id, status & STATUS_CHANNEL_MASK, message[1]) if is_note else None
        if not routes and (not is_note or is_note_on):
            return []

        if is_note_on:
            outputs = self._channel_coupler_outputs(device_id, message[1], routes)
            self._active_coupler_notes[note_key].append(outputs)
        elif is_note:
            matching_notes = self._active_coupler_notes.get(note_key)
            outputs = matching_notes.popleft() if matching_notes else []
            if matching_notes is not None and not matching_notes:
                self._active_coupler_notes.pop(note_key, None)
            if not outputs:
                if not routes:
                    return []
                outputs = self._channel_coupler_outputs(
                    device_id, message[1], routes
                )
            if not outputs:
                return []
        else:
            outputs = [(device_id, 0)]
            seen_outputs = {device_id}
            for output_id, _ in routes:
                if output_id not in seen_outputs:
                    outputs.append((output_id, 0))
                    seen_outputs.add(output_id)

        result = []
        for output_id, note in outputs:
            routed_message = message.copy()
            if is_note:
                routed_message[1] = note
            output_channel = self._channels[output_id] - 1
            if 0x80 <= status < 0xF0:
                routed_message[0] = command | output_channel
            result.append(routed_message)
        return result

    def _channel_coupler_outputs(
        self,
        input_id: str,
        note: int,
        routes: list[tuple[str, int]],
    ) -> list[tuple[str, int]]:
        outputs = [(input_id, note)]
        seen = set(outputs)
        for output_id, octave_shift in routes:
            shifted_note = note + octave_shift
            if not MIN_MIDI_NOTE <= shifted_note <= MAX_MIDI_NOTE:
                continue
            output = (output_id, shifted_note)
            if output not in seen:
                outputs.append(output)
                seen.add(output)
        return outputs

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
        with self._virtual_output_lock:
            if self._virtual_output is not None:
                self._virtual_output.send_message(message)
                log_tx("ORGANizer", self._virtual_endpoint_label(), message)

    def _virtual_endpoint_label(self) -> str:
        return f'host, virtual port "{self.virtual_port_name}"'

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
                    input_name=device.input_name,
                    output_name=device.output_name,
                    input_id=device.input_endpoint.stable_id,
                    output_id=device.output_endpoint.stable_id,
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
                "mirror_midi": self.router.mirror_midi,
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
        self._loaded_mirror_midi = True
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
