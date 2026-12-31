import logging
import queue
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

import rtmidi

from midi.exceptions import DeviceConnectionError, MidiException
from midi.traffic import describe_endpoint, log_rx, log_tx, log_tx_failed

logger = logging.getLogger(__name__)


class MidiEndpointDirection(str, Enum):
    INPUT = "input"
    OUTPUT = "output"


@dataclass(frozen=True)
class MidiEndpointInfo:
    stable_id: str
    name: str
    direction: MidiEndpointDirection
    port_index: int


@dataclass
class MidiEndpoint:
    name: str | None
    direction: MidiEndpointDirection
    stable_id: str | None = None
    port_index: int | None = None
    _port: Any = field(default=None, repr=False)
    _generation: int = field(default=0, repr=False)
    _lock: threading.RLock = field(
        default_factory=threading.RLock, repr=False
    )

    @property
    def connected(self) -> bool:
        with self._lock:
            return self._port is not None

    def _attach(self, port: Any, port_index: int) -> int:
        with self._lock:
            self._port = port
            self.port_index = port_index
            self._generation += 1
            return self._generation

    def send(self, message: list[int]) -> None:
        with self._lock:
            port = self._port
            if port is None:
                raise DeviceConnectionError(
                    f"MIDI {self.direction.value} endpoint "
                    f"'{self.name or ''}' is not connected"
                )
            try:
                port.send_message(message)
            except Exception:
                self._port = None
                self.port_index = None
                MidiDevice._close_port(port)
                raise

    def disconnect(self) -> None:
        with self._lock:
            port = self._port
            self._port = None
            self.port_index = None
            self._generation += 1
        MidiDevice._close_port(
            port, cancel_callback=self.direction is MidiEndpointDirection.INPUT
        )


@dataclass(frozen=True)
class MidiDeviceInfo:
    device_id: str
    name: str
    input_name: str | None
    output_name: str | None
    input_port: int | None
    output_port: int | None
    input_id: str | None = None
    output_id: str | None = None
    legacy_port_name: str | None = None


class MidiDevice:
    def __init__(
        self,
        name: str,
        device_id: str | None = None,
        *,
        input_name: str | None = None,
        output_name: str | None = None,
        input_port: int | None = None,
        output_port: int | None = None,
        input_id: str | None = None,
        output_id: str | None = None,
        input_enabled: bool = True,
        output_enabled: bool = True,
        rtmidi_module: Any = None,
    ) -> None:
        if not name:
            raise ValueError("A MIDI device name is required")
        self.name = name
        self.device_id = device_id or name
        self.input_enabled = input_enabled
        self.output_enabled = output_enabled
        self.input_name = (
            input_name if input_name is not None else name
        ) if input_enabled else None
        self.output_name = (
            output_name if output_name is not None else name
        ) if output_enabled else None
        self._input_port_hint = input_port
        self._output_port_hint = output_port
        self._rtmidi = rtmidi_module or rtmidi
        self.input_endpoint = MidiEndpoint(
            self.input_name,
            MidiEndpointDirection.INPUT,
            input_id or _fallback_endpoint_id("input", self.input_name),
            input_port,
        )
        self.output_endpoint = MidiEndpoint(
            self.output_name,
            MidiEndpointDirection.OUTPUT,
            output_id or _fallback_endpoint_id("output", self.output_name),
            output_port,
        )
        self._messages: queue.Queue[list[int]] = queue.Queue()
        self._driver_messages: queue.Queue[list[int]] = queue.Queue()
        self._listener_lock = threading.Lock()
        self._message_listeners: list[Callable[[list[int]], None]] = []
        # {cc: (low, high)} of a pedal: everything inside the program is 0..127.
        self.cc_ranges: dict[int, tuple[int, int]] = {}
        self._cc_sent: dict[int, tuple[int, int]] = {}  # cc -> (raw, value)
        # Optional engine hook: when set, driver-bound input goes here
        # (called on the rtmidi callback thread; must only enqueue) instead
        # of the polled ``_driver_messages`` queue.
        self._driver_sink: Callable[["MidiDevice", list[int]], None] | None = None
        # Called (with this device) after an endpoint disconnects or is lost.
        self._connection_listener: Callable[["MidiDevice"], None] | None = None

    @property
    def input_connected(self) -> bool:
        return self.input_endpoint.connected

    @property
    def output_connected(self) -> bool:
        return self.output_endpoint.connected

    @property
    def connected(self) -> bool:
        """Backward-compatible aggregate: at least one configured endpoint is open."""
        return self.input_connected or self.output_connected

    @classmethod
    def available_endpoints(
        cls, rtmidi_module: Any = None
    ) -> tuple[list[MidiEndpointInfo], list[MidiEndpointInfo]]:
        backend = rtmidi_module or rtmidi
        midi_in = backend.MidiIn()
        midi_out = backend.MidiOut()
        try:
            input_names = list(midi_in.get_ports())
            output_names = list(midi_out.get_ports())
        finally:
            cls._close_port(midi_in, cancel_callback=True)
            cls._close_port(midi_out)

        return (
            _endpoint_infos(input_names, MidiEndpointDirection.INPUT),
            _endpoint_infos(output_names, MidiEndpointDirection.OUTPUT),
        )

    @classmethod
    def available_devices(cls, rtmidi_module: Any = None) -> list[MidiDeviceInfo]:
        inputs, outputs = cls.available_endpoints(rtmidi_module)
        devices = [
            MidiDeviceInfo(
                device_id=endpoint.stable_id,
                name=endpoint.name,
                input_name=endpoint.name,
                output_name=None,
                input_port=endpoint.port_index,
                output_port=None,
                input_id=endpoint.stable_id,
            )
            for endpoint in inputs
        ]
        devices.extend(
            MidiDeviceInfo(
                device_id=endpoint.stable_id,
                name=endpoint.name,
                input_name=None,
                output_name=endpoint.name,
                input_port=None,
                output_port=endpoint.port_index,
                input_id=None,
                output_id=endpoint.stable_id,
            )
            for endpoint in outputs
        )
        return devices

    def _find_port(
        self,
        ports: Iterable[str],
        name: str,
        hint: int | None,
        direction: MidiEndpointDirection,
    ) -> int:
        port_names = list(ports)
        if hint is not None and 0 <= hint < len(port_names) and port_names[hint] == name:
            return hint
        try:
            return port_names.index(name)
        except ValueError as exc:
            raise DeviceConnectionError(
                f"MIDI {direction.value} port '{name}' is unavailable"
            ) from exc

    def connect_input(self) -> None:
        endpoint = self.input_endpoint
        midi_in = None
        try:
            with endpoint._lock:
                if not self.input_enabled or not self.input_name or endpoint._port:
                    return
                midi_in = self._rtmidi.MidiIn()
                ignore_types = getattr(midi_in, "ignore_types", None)
                if ignore_types is not None:
                    ignore_types(sysex=False, timing=False)
                index = self._find_port(
                    midi_in.get_ports(),
                    self.input_name,
                    self._input_port_hint,
                    MidiEndpointDirection.INPUT,
                )
                midi_in.open_port(index)
                generation = endpoint._attach(midi_in, index)
                midi_in.set_callback(
                    lambda event, timestamp=0.0: self._handle_callback(
                        event, timestamp, generation=generation
                    )
                )
        except Exception as exc:
            with endpoint._lock:
                if midi_in is not None and endpoint._port is midi_in:
                    endpoint._port = None
                    endpoint.port_index = None
                    endpoint._generation += 1
            self._close_port(midi_in, cancel_callback=True)
            if isinstance(exc, MidiException):
                raise
            raise DeviceConnectionError(
                f"Could not connect MIDI input '{self.input_name}' "
                f"for '{self.name}': {exc}"
            ) from exc

    def connect_output(self) -> None:
        endpoint = self.output_endpoint
        midi_out = None
        try:
            with endpoint._lock:
                if not self.output_enabled or not self.output_name or endpoint._port:
                    return
                midi_out = self._rtmidi.MidiOut()
                index = self._find_port(
                    midi_out.get_ports(),
                    self.output_name,
                    self._output_port_hint,
                    MidiEndpointDirection.OUTPUT,
                )
                midi_out.open_port(index)
                endpoint._attach(midi_out, index)
        except Exception as exc:
            with endpoint._lock:
                if midi_out is not None and endpoint._port is midi_out:
                    endpoint._port = None
                    endpoint.port_index = None
                    endpoint._generation += 1
            self._close_port(midi_out)
            if isinstance(exc, MidiException):
                raise
            raise DeviceConnectionError(
                f"Could not connect MIDI output '{self.output_name}' "
                f"for '{self.name}': {exc}"
            ) from exc

    def connect(self) -> None:
        errors: list[str] = []
        for connect_endpoint in (self.connect_input, self.connect_output):
            try:
                connect_endpoint()
            except DeviceConnectionError as exc:
                errors.append(str(exc))
        if errors:
            raise DeviceConnectionError("; ".join(errors))

    def update_info(self, info: MidiDeviceInfo, *, reconnect: bool = True) -> None:
        if info.device_id != self.device_id:
            raise ValueError("MIDI device identifiers cannot be changed")
        self.name = info.name
        input_endpoint = self.input_endpoint
        with input_endpoint._lock:
            input_id = info.input_id or _fallback_endpoint_id(
                "input", info.input_name
            )
            input_changed = (
                info.input_name != self.input_name
                or input_id != input_endpoint.stable_id
            )
            old_input = input_endpoint._port if input_changed else None
            if input_changed:
                input_endpoint._port = None
                input_endpoint.port_index = None
                input_endpoint._generation += 1
            self.input_name = info.input_name
            self.input_enabled = info.input_name is not None
            self._input_port_hint = info.input_port
            input_endpoint.name = info.input_name
            input_endpoint.stable_id = input_id
            if input_endpoint._port is None:
                input_endpoint.port_index = info.input_port

        output_endpoint = self.output_endpoint
        with output_endpoint._lock:
            output_id = info.output_id or _fallback_endpoint_id(
                "output", info.output_name
            )
            output_changed = (
                info.output_name != self.output_name
                or output_id != output_endpoint.stable_id
            )
            old_output = output_endpoint._port if output_changed else None
            if output_changed:
                output_endpoint._port = None
                output_endpoint.port_index = None
                output_endpoint._generation += 1
            self.output_name = info.output_name
            self.output_enabled = info.output_name is not None
            self._output_port_hint = info.output_port
            output_endpoint.name = info.output_name
            output_endpoint.stable_id = output_id
            if output_endpoint._port is None:
                output_endpoint.port_index = info.output_port

        self._close_port(old_input, cancel_callback=True)
        self._close_port(old_output)
        errors: list[str] = []
        if reconnect and input_changed:
            try:
                self.connect_input()
            except DeviceConnectionError as exc:
                errors.append(str(exc))
        if reconnect and output_changed:
            try:
                self.connect_output()
            except DeviceConnectionError as exc:
                errors.append(str(exc))
        if errors:
            raise DeviceConnectionError("; ".join(errors))

    def _handle_callback(
        self,
        event: Any,
        timestamp: float = 0.0,
        *,
        generation: int | None = None,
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
            # LOG: logger.warning("Ignoring malformed MIDI input from %s", self.name)
            return
        if not packet:
            return
        packet = self.scale_input(packet)
        with self.input_endpoint._lock:
            if (
                self.input_endpoint._port is None
                or (
                    generation is not None
                    and generation != self.input_endpoint._generation
                )
            ):
                return
            self._messages.put(packet)
            sink = self._driver_sink
            if sink is None:
                self._driver_messages.put(packet)
            else:
                # The engine's input thread logs and notifies listeners
                # (``_notify_received``); the rtmidi thread only enqueues.
                sink(self, packet)
                return
        self._notify_received(packet)

    def _notify_received(self, packet: list[int]) -> None:
        """Log ``packet`` and call the message listeners."""
        # LOG: log_rx(
        # LOG:     describe_endpoint(self.name, self.device_id, self.input_name),
        # LOG:     "ORGANizer",
        # LOG:     packet,
        # LOG: )
        with self._listener_lock:
            listeners = tuple(self._message_listeners)
        for listener in listeners:
            try:
                listener(packet.copy())
            except Exception:
                # LOG: logger.exception("MIDI message listener failed for %s", self.name)
                pass  # LOG: placeholder

    def add_message_listener(
        self, listener: Callable[[list[int]], None]
    ) -> Callable[[], None]:
        with self._listener_lock:
            self._message_listeners.append(listener)

        def remove_listener() -> None:
            with self._listener_lock:
                if listener in self._message_listeners:
                    self._message_listeners.remove(listener)

        return remove_listener

    def get_messages(self, *, clear: bool = True) -> list[list[int]]:
        messages: list[list[int]] = []
        if not clear:
            with self._messages.mutex:
                return list(self._messages.queue)
        while True:
            try:
                messages.append(self._messages.get_nowait())
            except queue.Empty:
                return messages

    def clear_messages(self) -> None:
        while True:
            try:
                self._messages.get_nowait()
            except queue.Empty:
                return

    def scale_input(self, packet: list[int]) -> list[int]:
        """A ranged CC as 0..127; a mirror of what was sent comes back exactly."""
        span = self._cc_range(packet)
        if span is None:
            return packet
        low, high = span
        cc, raw = packet[1], packet[2]
        sent = self._cc_sent.get(cc)
        if sent is not None and sent[0] == raw:
            value = sent[1]
        else:
            value = max(0, min(127, round((raw - low) * 127 / (high - low))))
        return [packet[0], cc, value]

    def scale_output(self, packet: list[int]) -> list[int]:
        """0..127 as the pedal's own range."""
        span = self._cc_range(packet)
        if span is None:
            return packet
        low, high = span
        raw = round(low + packet[2] * (high - low) / 127)
        self._cc_sent[packet[1]] = (raw, packet[2])
        return [packet[0], packet[1], raw]

    def _cc_range(self, packet: list[int]) -> tuple[int, int] | None:
        if len(packet) != 3 or packet[0] & 0xF0 != 0xB0:
            return None
        return self.cc_ranges.get(packet[1])

    def send_message(self, message: Iterable[int]) -> None:
        packet = [int(value) for value in message]
        if not packet or any(value < 0 or value > 255 for value in packet):
            raise ValueError("A MIDI message must contain bytes in the range 0-255")
        packet = self.scale_output(packet)
        target = describe_endpoint(self.name, self.device_id, self.output_name)
        try:
            self.output_endpoint.send(packet)
        except DeviceConnectionError as exc:
            # LOG: log_tx_failed("ORGANizer", target, packet, str(exc))
            raise
        except Exception as exc:
            # LOG: log_tx_failed("ORGANizer", target, packet, str(exc))
            self._notify_connection_change()  # endpoint dropped its port
            # LOG: logger.warning(
            # LOG:     "MIDI output '%s' became unavailable while sending to '%s': %s",
            # LOG:     self.output_name,
            # LOG:     self.name,
            # LOG:     exc,
            # LOG: )
            raise DeviceConnectionError(
                f"Could not send MIDI message to output '{self.output_name}' "
                f"for '{self.name}': {exc}"
            ) from exc
        else:
            # LOG: log_tx("ORGANizer", target, packet)
            pass  # LOG: placeholder

    def _set_driver_sink(
        self, sink: Callable[["MidiDevice", list[int]], None] | None
    ) -> None:
        with self.input_endpoint._lock:
            self._driver_sink = sink

    def _get_driver_message(self) -> list[int] | None:
        if not self.input_connected:
            return None
        try:
            return self._driver_messages.get_nowait()
        except queue.Empty:
            return None

    @staticmethod
    def _close_port(port: Any, *, cancel_callback: bool = False) -> None:
        if port is None:
            return
        try:
            if cancel_callback:
                cancel = getattr(port, "cancel_callback", None)
                if cancel is not None:
                    cancel()
            if getattr(port, "is_port_open", lambda: False)():
                port.close_port()
        except Exception:
            # LOG: logger.exception("Error closing a MIDI port")
            pass  # LOG: placeholder

    def _set_connection_listener(
        self, listener: Callable[["MidiDevice"], None] | None
    ) -> None:
        self._connection_listener = listener

    def _notify_connection_change(self) -> None:
        listener = self._connection_listener
        if listener is None:
            return
        try:
            listener(self)
        except Exception:
            # LOG: logger.exception("MIDI connection listener failed")
            pass  # LOG: placeholder

    def disconnect_input(self) -> None:
        self.input_endpoint.disconnect()
        self._notify_connection_change()

    def disconnect_output(self) -> None:
        self.output_endpoint.disconnect()
        self._notify_connection_change()

    def disconnect(self) -> None:
        self.input_endpoint.disconnect()
        self.output_endpoint.disconnect()
        self._notify_connection_change()

    close = disconnect

    def __repr__(self) -> str:
        return f"MidiDevice(name={self.name!r}, device_id={self.device_id!r})"


def _endpoint_infos(
    names: list[str], direction: MidiEndpointDirection
) -> list[MidiEndpointInfo]:
    occurrences: dict[str, int] = {}
    endpoints = []
    for port_index, name in enumerate(names):
        occurrence = occurrences.get(name, 0) + 1
        occurrences[name] = occurrence
        stable_id = f"rtmidi:{direction.value}:{name}"
        if occurrence > 1:
            stable_id = f"{stable_id}#{occurrence}"
        endpoints.append(
            MidiEndpointInfo(stable_id, name, direction, port_index)
        )
    return endpoints


def _fallback_endpoint_id(direction: str, name: str | None) -> str | None:
    return f"rtmidi:{direction}:{name}" if name is not None else None
