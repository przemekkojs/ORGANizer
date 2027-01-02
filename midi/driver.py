import logging
import re
import queue
import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

import rtmidi

from midi import channel_mapping
from midi import sostenuto as sostenuto_ops
from midi import couplers as coupler_ops
from midi import driver_config
from midi.channel_mapping import AssignedChannelMapping, ChannelMappingStrategy
from midi.config import ConfigStore
from midi.constants import (
    DEFAULT_OCTAVE_INTERVAL,
    MAX_MIDI_NOTE,
    MIDI_CHANNELS,
    NOTE_OFF,
    NOTE_ON,
    RESERVED_LOGICAL_CHANNELS,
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
from midi.keyboard_options import KeyOptions
from midi.note_holds import NoteHoldTracker
from midi import accompaniment as accompaniment_ops
from midi.router import MidiRouter
from midi.traffic import log_rx, log_tx
from midi.zones import InputZone

logger = logging.getLogger(__name__)


_INDEX_SUFFIX = re.compile(r" \d+$")


def _base_port_name(name: str | None) -> str | None:
    """Strip the trailing `` <digits>`` index Windows rtmidi appends."""
    return None if name is None else _INDEX_SUFFIX.sub("", name)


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
        self._note_holds = NoteHoldTracker()
        self._sostenuto: set[int] = set()  # logical channels, midi.sostenuto
        self._channel_couplers: list[tuple[str, str, int]] | None = None
        # The same by logical channel (the app); one of the two is in use.
        self._keyboard_couplers: list[tuple[int, int, int]] | None = None
        self._edge_couplers: list[tuple[int, int, int, str]] = []  # bass, melody
        self._transpose = 0  # semitones, every keyboard
        self._key_options: dict[int, KeyOptions] = {}  # by logical channel
        self._keyboard_message_listeners: tuple[Callable[[list[int]], None], ...] = ()
        # device id -> its input zones; a device without any plays its channel.
        self._input_zones: dict[str, list[InputZone]] = {}
        # App hook: True consumes a device message (no host, no coupling, no
        # note tap). Read without a lock; called on the input thread.
        self._message_filter: Callable[[str, list[int]], bool] | None = None
        self._virtual_input: Any = None
        self._virtual_output: Any = None
        self._virtual_midi_error: str | None = None
        self._virtual_input_available = False
        self._virtual_output_available = False
        self._virtual_backend_name: str | None = None
        self._external_messages: queue.Queue[list[int]] = queue.Queue()
        self._external_message_listeners: list[Callable[[list[int]], None]] = []
        self._external_listener_lock = threading.Lock()
        # Note tap: an immutable tuple replaced on change, so the send path
        # reads it without a lock (empty tuple = fast path).
        self._virtual_note_listeners: tuple[Callable[[int, int, bool], None], ...] = ()
        self._virtual_note_listener_lock = threading.Lock()
        # Unison tap (couplers.unison_notes): what sounds now, and the changes
        # not yet reported; both under the driver lock.
        self._unison_note_listeners: tuple[Callable[[int, int, bool], None], ...] = ()
        self._unison_held: set[tuple[int, int]] = set()
        self._unison_pending: list[tuple[int, int, bool, bool]] = []  # ..., direct
        # The same for a keyboard's own keys (couplers.direct_notes).
        self._direct_note_listeners: tuple[Callable[[int, int, bool], None], ...] = ()
        self._direct_held: set[tuple[int, int]] = set()
        self._accompanist: Callable[..., Any] | None = None
        self._accompanist_channel: int | None = None
        self._accompaniment_pending: list[tuple[int, bool, int]] = []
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
            # LOG: logger.warning("%s", self.configuration_error)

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
                # LOG: logger.warning("%s", self.configuration_error)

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
        """Physical devices, hiding exactly the configured virtual port names."""
        hidden = self._virtual_endpoint_names()
        return [
            item
            for item in MidiDevice.available_devices(self._rtmidi)
            if _base_port_name(item.input_name) not in hidden
            and _base_port_name(item.output_name) not in hidden
        ]

    def _virtual_endpoint_names(self) -> set[str]:
        return {self.virtual_port_name}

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
        return driver_config.load_configuration(self, data)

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
            channel = self._channels.pop(device_id, None)
            # Other devices keep holding a keyboard that zones point them at.
            targeted = {
                zone.target
                for other, zones in self._input_zones.items()
                if other != device_id
                for zone in zones
            }
            # Sostenuto notes of the keyboard that goes away end with it.
            gone = () if channel in targeted else (channel,)
            stopped = sostenuto_ops.release_holds(self, gone)
            stopped += self._note_holds.drop_device(device_id, gone)
            accompaniment = accompaniment_ops.drop(self)
            self._collect_unison()
            self.connection_errors.pop(device_id, None)
            self._save_configuration()
        for message in accompaniment:
            self._send_keyboard_message(message)
        # Keys held on the device would otherwise sound for ever.
        for output_channel, note in stopped:
            self._send_keyboard_message(
                [NOTE_OFF | (output_channel - 1), note, 0])
        self._flush_unison()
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
        return driver_config.save_device_endpoint_assignment(
            self,
            device_id,
            input_name=input_name,
            output_name=output_name,
            input_id=input_id,
            output_id=output_id,
        )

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
        return coupler_ops.set_couple_up(self, device, enabled)

    def set_couple_down(self, device: MidiDevice | str, enabled: bool) -> None:
        return coupler_ops.set_couple_down(self, device, enabled)

    def set_channel_couplers(
        self, couplers: Iterable[tuple[str, str, int]]
    ) -> None:
        return coupler_ops.set_channel_couplers(self, couplers)

    @property
    def transpose(self) -> int:
        return self._transpose

    def set_transpose(self, semitones: int) -> None:
        """Shift every keyboard by -11..+11 semitones; held keys move."""
        return coupler_ops.set_transpose(self, semitones)

    def set_key_options(self, options: Mapping[int, KeyOptions]) -> None:
        """Compass, short octave, no C# and inversion per keyboard (logical
        channel), the full set; held keys move."""
        return coupler_ops.set_key_options(self, options)

    def set_keyboard_couplers(
        self, routes: Iterable[tuple]
    ) -> None:
        return coupler_ops.set_keyboard_couplers(self, routes)

    def _follow_accompaniment(self) -> None:
        """Ask the accompanist about the keys just sent and play its answer."""
        if not self._accompaniment_pending:
            return
        with self._lock:
            pending, self._accompaniment_pending = self._accompaniment_pending, []
            messages: list[list[int]] = []
            if self._accompanist is not None:
                for note, on, velocity in pending:
                    messages.extend(
                        accompaniment_ops.follow(self, note, on, velocity))
            if messages and self._edge_couplers:
                messages.extend(coupler_ops.retarget_held_notes(self))
            self._collect_unison()
        for message in messages:
            self._send_keyboard_message(message)

    def set_accompanist(self, channel: int | None, accompanist) -> None:
        """Add keys to those of keyboard ``channel`` (1..16): ``accompanist(note,
        on)`` is asked after each of them (the note before the transposer;
        ``(None, False)``: they are all gone) and returns the whole set of
        (channel, note) to hold, or None to leave it. Runs on the input thread
        under the driver lock. ``(None, None)`` releases everything."""
        with self._lock:
            messages = accompaniment_ops.apply(self, (), 0)
            self._accompanist_channel = channel
            self._accompanist = accompanist
            self._collect_unison()
        for message in messages:
            self._send_keyboard_message(message)
        self._flush_unison()

    def set_input_zones(self, zones: Iterable[InputZone]) -> None:
        return coupler_ops.set_input_zones(self, zones)

    def set_sostenuto(self, channels: Iterable[int]) -> None:
        """Keyboards (logical channels) whose released keys keep sounding;
        the full set."""
        return sostenuto_ops.set_sostenuto(self, channels)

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
                # LOG: logger.warning("%s", exc)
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
            accompaniment = accompaniment_ops.drop(self)
            self._note_holds.clear()
            self._collect_unison()
            virtual_input = self._virtual_input
            self._virtual_input = None
            self._virtual_input_available = False
            self._virtual_output_available = False
            devices = tuple(self._devices.values())
        for message in accompaniment:
            self._send_keyboard_message(message)
        with self._virtual_output_lock:
            virtual_output = self._virtual_output
            self._virtual_output = None
        MidiDevice._close_port(virtual_input, cancel_callback=True)
        MidiDevice._close_port(virtual_output)
        for device in devices:
            device.disconnect()
        self._flush_unison()

    def set_message_filter(
        self, consumes: Callable[[str, list[int]], bool] | None
    ) -> None:
        """Install ``consumes(device_id, physical_message) -> bool``, or
        ``None`` to remove it. ``True`` means the device message is not sent
        to the virtual output, not coupled and not reported to the note tap;
        the router mirror still runs. The filter runs on the input thread
        without the driver lock held; an exception counts as ``False``."""
        self._message_filter = consumes

    def _filter_consumes(self, device_id: str, packet: list[int]) -> bool:
        consumes = self._message_filter
        if consumes is None:
            return False
        try:
            return bool(consumes(device_id, list(packet)))
        except Exception:
            # LOG: logger.exception("MIDI message filter failed")
            return False

    def process_device_message(
        self, device: MidiDevice | str, message: Iterable[int]
    ) -> None:
        with self._lock:
            device_id = self._require_device(device)
            packet = self._normalize_message(message)
        if not packet:
            return
        consumed = self._filter_consumes(device_id, packet)
        with self._lock:
            logical_message = self._map_to_logical(device_id, packet)
            virtual_messages = (
                [] if consumed else self._couple_message(device_id, packet)
            )
        for virtual_message in virtual_messages:
            self._send_keyboard_message(virtual_message)
        self._follow_accompaniment()
        self._flush_unison()
        self.router.process_message(device_id, logical_message)

    def press_virtual_key(self, channel: int, note: int, on: bool) -> None:
        """A key of an on-screen keyboard on logical channel 1..16: it goes the
        way of a device key (keyboard options, transposer, sostenuto, couplers,
        accompanist, taps, host), without input zones or the router."""
        self._validate_channel(channel)
        if not isinstance(note, int) or not 0 <= note <= MAX_MIDI_NOTE:
            raise ValueError("Note must be between 0 and 127")
        with self._lock:
            messages = coupler_ops.virtual_key(self, channel, note, bool(on))
        for message in messages:
            self._send_keyboard_message(message)
        self._follow_accompaniment()
        self._flush_unison()

    def release_virtual_keys(self) -> None:
        """Let go of every key held by :meth:`press_virtual_key`."""
        with self._lock:
            keys = [key for key in self._note_holds.held_keys()
                    if key[0] == coupler_ops.VIRTUAL]
        for _, channel, note in keys:
            self.press_virtual_key(channel + 1, note, False)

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
                # LOG: logger.warning(
                # LOG:     "Ignoring MIDI message for unassigned logical channel %s",
                # LOG:     logical_channel,
                # LOG: )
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
                        # LOG: logger.exception("Could not process MIDI input from %s", device)
                        pass  # LOG: placeholder
                    except Exception:
                        # LOG: logger.exception("Unexpected error processing MIDI input")
                        pass  # LOG: placeholder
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
                            # LOG: logger.exception("External MIDI message listener failed")
                            pass  # LOG: placeholder
                    self.process_external_message(message)
                except DeviceConnectionError:
                    # LOG: logger.exception("Could not send external MIDI message")
                    pass  # LOG: placeholder
                except Exception:
                    # LOG: logger.exception("Unexpected error processing external MIDI input")
                    pass  # LOG: placeholder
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
            
            # LOG: logger.warning("%s", self._virtual_midi_error)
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
            # LOG: logger.warning("Ignoring malformed MIDI input on virtual input port")
            return
        if packet:
            self._external_messages.put(packet)
            # LOG: log_rx(self._virtual_endpoint_label(), "ORGANizer", packet)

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
        return channel_mapping.map_to_logical(self, device_id, message)

    def _map_to_physical(
        self,
        device_id: str,
        message: list[int],
        logical_channel: int | None,
    ) -> list[int]:
        return channel_mapping.map_to_physical(
            self, device_id, message, logical_channel
        )

    def _couple_message(self, device_id: str, message: list[int]) -> list[list[int]]:
        return coupler_ops.couple_message(self, device_id, message)

    def _coupled_notes(self, device_id: str, note: int) -> list[int]:
        return coupler_ops.coupled_notes(self, device_id, note)

    def _channel_couple_messages(
        self, device_id: str, message: list[int]
    ) -> list[list[int]]:
        return coupler_ops.channel_couple_messages(self, device_id, message)

    def _channel_coupler_outputs(
        self,
        input_id: str,
        note: int,
        routes: list[tuple[str, int]],
    ) -> list[tuple[str, int]]:
        return coupler_ops.channel_coupler_outputs(self, input_id, note, routes)

    def _set_coupling(
        self, device: MidiDevice | str, direction: str, enabled: bool
    ) -> None:
        return coupler_ops.set_coupling(self, device, direction, enabled)

    def add_virtual_note_listener(
        self, listener: Callable[[int, int, bool], None]
    ) -> Callable[[], None]:
        """Call ``listener(logical_channel, note, on)`` for every keyboard
        Note On/Off (device input after couplers, and coupler held-note
        retargets) on an ordinary channel (not 12-15), whether or not the
        virtual output is available. Engine control sends and
        ``send_virtual_message`` are not reported. Runs on the sending
        thread, so it must be cheap and never block. Returns an idempotent
        remover."""
        with self._virtual_note_listener_lock:
            self._virtual_note_listeners = (*self._virtual_note_listeners, listener)
        removed = False

        def remove() -> None:
            nonlocal removed
            with self._virtual_note_listener_lock:
                if removed:
                    return
                removed = True
                listeners = list(self._virtual_note_listeners)
                for index, item in enumerate(listeners):
                    if item is listener:
                        del listeners[index]
                        break
                self._virtual_note_listeners = tuple(listeners)

        return remove

    def _notify_virtual_note(self, message: list[int]) -> None:
        listeners = self._virtual_note_listeners
        if not listeners:
            return
        if len(message) < 3:
            return
        command = message[0] & STATUS_COMMAND_MASK
        if command != NOTE_ON and command != NOTE_OFF:
            return
        channel = (message[0] & STATUS_CHANNEL_MASK) + 1
        if channel in RESERVED_LOGICAL_CHANNELS:
            return
        note = message[1]
        on = command == NOTE_ON and message[2] > 0
        for listener in listeners:
            try:
                listener(channel, note, on)
            except Exception:
                # LOG: logger.exception("Virtual note listener failed")
                pass  # LOG: placeholder

    def add_unison_note_listener(
        self, listener: Callable[[int, int, bool], None]
    ) -> Callable[[], None]:
        """Call ``listener(logical_channel, note, on)`` when a note starts or
        stops reaching a keyboard at unison (``couplers.unison_notes``; played
        takes too). Same rules as :meth:`add_virtual_note_listener`; returns an
        idempotent remover."""
        with self._virtual_note_listener_lock:
            self._unison_note_listeners += (listener,)

        def remove() -> None:
            with self._virtual_note_listener_lock:
                self._unison_note_listeners = tuple(
                    item for item in self._unison_note_listeners
                    if item is not listener)

        return remove

    def add_direct_note_listener(
        self, listener: Callable[[int, int, bool], None]
    ) -> Callable[[], None]:
        """As :meth:`add_unison_note_listener`, for the keys of a keyboard
        itself (``couplers.direct_notes``)."""
        with self._virtual_note_listener_lock:
            self._direct_note_listeners += (listener,)

        def remove() -> None:
            with self._virtual_note_listener_lock:
                self._direct_note_listeners = tuple(
                    item for item in self._direct_note_listeners
                    if item is not listener)

        return remove

    def play_direct_note(self, channel: int, note: int, on: bool) -> None:
        """Report a direct note of a recorded take; nothing is sent out."""
        for listener in self._direct_note_listeners:
            try:
                listener(channel, note, on)
            except Exception:
                pass  # LOG: placeholder

    def play_unison_note(self, channel: int, note: int, on: bool) -> None:
        """Report a unison note of a recorded take; nothing is sent out."""
        for listener in self._unison_note_listeners:
            try:
                listener(channel, note, on)
            except Exception:
                pass  # LOG: placeholder

    def _collect_unison(self) -> None:
        """Note what changed in the unison and direct notes; the caller holds
        the lock."""
        for direct, find, attribute in (
                (False, coupler_ops.unison_notes, "_unison_held"),
                (True, coupler_ops.direct_notes, "_direct_held")):
            held, before = find(self), getattr(self, attribute)
            self._unison_pending.extend(
                (*note, False, direct) for note in sorted(before - held))
            self._unison_pending.extend(
                (*note, True, direct) for note in sorted(held - before))
            setattr(self, attribute, held)

    def _flush_unison(self) -> None:
        """Report the collected changes; call without the lock."""
        with self._lock:
            events, self._unison_pending = self._unison_pending, []
        for channel, note, on, direct in events:
            play = self.play_direct_note if direct else self.play_unison_note
            play(channel, note, on)

    def add_keyboard_message_listener(
        self, listener: Callable[[list[int]], None]
    ) -> Callable[[], None]:
        """Call ``listener(message)`` for every keyboard-originated virtual
        message, velocity and controllers included (the recorder). Same rules
        as :meth:`add_virtual_note_listener`; returns an idempotent remover."""
        with self._virtual_note_listener_lock:
            self._keyboard_message_listeners += (listener,)

        def remove() -> None:
            with self._virtual_note_listener_lock:
                self._keyboard_message_listeners = tuple(
                    item for item in self._keyboard_message_listeners
                    if item is not listener)

        return remove

    def play_keyboard_message(self, message: Iterable[int]) -> None:
        """Send a recorded keyboard message as it is: no couplers, no
        transposer."""
        packet = self._normalize_message(message)
        if packet:
            self._send_keyboard_message(packet)

    def _send_keyboard_message(self, message: list[int]) -> None:
        """Send a keyboard-originated virtual message (device input after
        couplers, or a coupler retarget) and report it to the note tap.
        Control traffic uses ``_send_virtual_message`` directly and is not
        reported."""
        self._notify_virtual_note(message)
        for listener in self._keyboard_message_listeners:
            try:
                listener(list(message))
            except Exception:
                pass  # LOG: placeholder
        self._send_virtual_message(message)

    def _send_virtual_message(self, message: list[int]) -> None:
        with self._virtual_output_lock:
            if self._virtual_output is not None:
                self._virtual_output.send_message(message)
                # LOG: log_tx("ORGANizer", self._virtual_endpoint_label(), message)

    def _virtual_endpoint_label(self) -> str:
        return f'host, virtual port "{self.virtual_port_name}"'

    def _save_configuration(self) -> None:
        return driver_config.save_configuration(self)

    def _reset_loaded_configuration(self) -> None:
        return driver_config.reset_loaded_configuration(self)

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
