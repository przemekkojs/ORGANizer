import logging
import queue
import threading
from dataclasses import dataclass
from collections.abc import Callable, Iterable
from typing import Any

import rtmidi

from midi.exceptions import DeviceConnectionError, MidiException

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class MidiDeviceInfo:
    device_id: str
    name: str
    input_name: str | None
    output_name: str | None
    input_port: int | None
    output_port: int | None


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
        input_enabled: bool = True,
        output_enabled: bool = True,
        rtmidi_module: Any = None,
    ) -> None:
        if not name:
            raise ValueError("A MIDI device name is required")
        if not input_enabled and not output_enabled:
            raise ValueError("A MIDI device must have an input or output port")
        self.name = name
        self.device_id = device_id or name
        self.input_enabled = input_enabled
        self.output_enabled = output_enabled
        self.input_name = (
            input_name if input_name is not None else name
        ) if input_enabled else ""
        self.output_name = (
            output_name if output_name is not None else name
        ) if output_enabled else ""
        self._input_port_hint = input_port
        self._output_port_hint = output_port
        self._rtmidi = rtmidi_module or rtmidi
        self._input: Any = None
        self._output: Any = None
        self._messages: queue.Queue[list[int]] = queue.Queue()
        self._driver_messages: queue.Queue[list[int]] = queue.Queue()
        self._listener_lock = threading.Lock()
        self._message_listeners: list[Callable[[list[int]], None]] = []

    @property
    def connected(self) -> bool:
        return (
            (not self.input_enabled or self._input is not None)
            and (not self.output_enabled or self._output is not None)
        )

    @classmethod
    def available_devices(cls, rtmidi_module: Any = None) -> list[MidiDeviceInfo]:
        rtmidi_backend = rtmidi_module or rtmidi
        midi_in = rtmidi_backend.MidiIn()
        midi_out = rtmidi_backend.MidiOut()
        try:
            inputs = list(midi_in.get_ports())
            outputs = list(midi_out.get_ports())
        finally:
            cls._close_port(midi_in, cancel_callback=True)
            cls._close_port(midi_out)

        used_outputs: set[int] = set()
        endpoints: list[tuple[str | None, str | None, int | None, int | None]] = []
        for input_port, input_name in enumerate(inputs):
            output_port = next(
                (
                    index
                    for index, output_name in enumerate(outputs)
                    if index not in used_outputs and output_name == input_name
                ),
                None,
            )
            if output_port is not None:
                used_outputs.add(output_port)
            endpoints.append((input_name, input_name if output_port is not None else None,
                              input_port, output_port))
        for output_port, output_name in enumerate(outputs):
            if output_port not in used_outputs:
                endpoints.append((None, output_name, None, output_port))

        occurrences: dict[str, int] = {}
        devices: list[MidiDeviceInfo] = []
        for input_name, output_name, input_port, output_port in endpoints:
            name = input_name or output_name
            if name is None:
                continue
            identity = f"{input_name or ''}|{output_name or ''}"
            occurrence = occurrences.get(identity, 0) + 1
            occurrences[identity] = occurrence
            device_id = f"rtmidi:{identity}"
            if occurrence > 1:
                device_id = f"{device_id}#{occurrence}"
            devices.append(
                MidiDeviceInfo(
                    device_id=device_id,
                    name=name,
                    input_name=input_name,
                    output_name=output_name,
                    input_port=input_port,
                    output_port=output_port,
                )
            )
        return devices

    def _find_port(self, ports: Iterable[str], name: str, hint: int | None) -> int:
        port_names = list(ports)
        if hint is not None and 0 <= hint < len(port_names) and port_names[hint] == name:
            return hint
        try:
            return port_names.index(name)
        except ValueError as exc:
            raise DeviceConnectionError(f"MIDI port '{name}' is unavailable") from exc

    def connect(self) -> None:
        if self.connected:
            return
        midi_in = None
        midi_out = None
        try:
            if self.input_enabled:
                midi_in = self._rtmidi.MidiIn()
                ignore_types = getattr(midi_in, "ignore_types", None)
                if ignore_types is not None:
                    ignore_types(sysex=False, timing=False, sensing=False)
                input_index = self._find_port(
                    midi_in.get_ports(), self.input_name, self._input_port_hint
                )
                midi_in.open_port(input_index)
                midi_in.set_callback(self._handle_callback)

            if self.output_enabled:
                midi_out = self._rtmidi.MidiOut()
                output_index = self._find_port(
                    midi_out.get_ports(), self.output_name, self._output_port_hint
                )
                midi_out.open_port(output_index)
        except Exception as exc:
            self._close_port(midi_in, cancel_callback=True)
            self._close_port(midi_out)
            if isinstance(exc, MidiException):
                raise
            raise DeviceConnectionError(
                f"Could not connect to MIDI device '{self.name}': {exc}"
            ) from exc
        self._input = midi_in
        self._output = midi_out

    def update_info(self, info: MidiDeviceInfo) -> None:
        if self.connected:
            raise DeviceConnectionError(
                "Disconnect the MIDI device before updating its port information"
            )
        if info.device_id != self.device_id:
            raise ValueError("MIDI device identifiers cannot be changed")
        self.name = info.name
        self.input_name = info.input_name or ""
        self.output_name = info.output_name or ""
        self.input_enabled = info.input_name is not None
        self.output_enabled = info.output_name is not None
        self._input_port_hint = info.input_port
        self._output_port_hint = info.output_port

    def _handle_callback(self, event: Any, timestamp: float = 0.0) -> None:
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
            logger.warning("Ignoring malformed MIDI input from %s", self.name)
            return
        if not packet:
            return
        self._messages.put(packet)
        self._driver_messages.put(packet)
        with self._listener_lock:
            listeners = tuple(self._message_listeners)
        for listener in listeners:
            try:
                listener(packet.copy())
            except Exception:
                logger.exception("MIDI message listener failed for %s", self.name)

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

    def send_message(self, message: Iterable[int]) -> None:
        if self._output is None:
            raise DeviceConnectionError(f"MIDI device '{self.name}' is not connected")
        packet = [int(value) for value in message]
        if not packet or any(value < 0 or value > 255 for value in packet):
            raise ValueError("A MIDI message must contain bytes in the range 0-255")
        try:
            self._output.send_message(packet)
        except Exception as exc:
            raise DeviceConnectionError(
                f"Could not send MIDI message to '{self.name}': {exc}"
            ) from exc

    def _get_driver_message(self) -> list[int] | None:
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
            logger.exception("Error closing a MIDI port")

    def disconnect(self) -> None:
        input_port, output_port = self._input, self._output
        self._input = None
        self._output = None
        self._close_port(input_port, cancel_callback=True)
        self._close_port(output_port)

    close = disconnect

    def __repr__(self) -> str:
        return f"MidiDevice(name={self.name!r}, device_id={self.device_id!r})"
