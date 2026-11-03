"""Two-port, queue-driven MIDI engine.

``MidiCommunicationDriver`` reuses ``MidiDriver``'s device registry, config,
channel mapping, couplers and router, but replaces the single loopMIDI port
with two:

* ``ORGANizer-Input``  (apps -> ORGANizer): read only.
* ``ORGANizer-Output`` (ORGANizer -> apps): write only, never opened as input.

and the 5 ms polling loop with two threads blocking on queues. rtmidi
callbacks only ``put_nowait`` onto the input queue; all mapping, logging and
listener dispatch happens on the input thread.
"""

import logging
import queue
import re
import threading
from pathlib import Path
from typing import Any, Callable

from midi.device import MidiDevice
from midi.driver import MidiDriver
from midi.exceptions import DeviceConnectionError, MissingDeviceError
from midi.traffic import log_rx, log_tx, log_tx_failed

logger = logging.getLogger(__name__)

DEFAULT_INPUT_PORT_NAME = "ORGANizer-Input"
DEFAULT_OUTPUT_PORT_NAME = "ORGANizer-Output"
DEFAULT_QUEUE_SIZE = 10000

_SOURCE_DEVICE = "device"
_SOURCE_INPUT_PORT = "input_port"
ORIGIN_EXTERNAL = "external"
ORIGIN_ROUTER = "router"
_INDEX_SUFFIX = re.compile(r" \d+$")


def _base_port_name(name: str) -> str:
    """Strip the trailing `` <digits>`` index Windows rtmidi appends."""
    return _INDEX_SUFFIX.sub("", name)


class MidiCommunicationDriver(MidiDriver):
    def __init__(
        self,
        config_path: str | Path | None = "midi_config.json",
        *,
        input_port_name: str = DEFAULT_INPUT_PORT_NAME,
        output_port_name: str = DEFAULT_OUTPUT_PORT_NAME,
        input_queue_size: int = DEFAULT_QUEUE_SIZE,
        output_queue_size: int = DEFAULT_QUEUE_SIZE,
        **kwargs: Any,
    ) -> None:
        # Set before the base constructor: it loads (and may migrate) config.
        self.input_port_name = input_port_name
        self.output_port_name = output_port_name
        self._input_queue: queue.Queue[tuple[str, Any, list[int]] | None] = (
            queue.Queue(maxsize=input_queue_size)
        )
        self._output_queue: queue.Queue[list[int] | None] = queue.Queue(
            maxsize=output_queue_size
        )
        self._input_overflow_count = 0
        self._output_overflow_count = 0
        self._input_thread: threading.Thread | None = None
        self._output_thread: threading.Thread | None = None
        self.input_thread_name = "MidiCommunicationDriver-Input"
        self.output_thread_name = "MidiCommunicationDriver-Output"
        # Confirmation hook: called on the input thread for every external
        # message on the Input port, before process_external_message.
        self.on_input_message: Callable[[list[int]], None] = _noop
        # Origin of sends made on the current thread ("router" while the
        # router mirrors); Input-port callbacks fired synchronously from such
        # a send (a loopback) are tagged with it.
        self._send_origin = threading.local()
        super().__init__(config_path, **kwargs)

    # -- status ---------------------------------------------------------

    @property
    def running(self) -> bool:
        return any(thread.is_alive() for thread in self._engine_threads())

    @property
    def input_overflow_count(self) -> int:
        return self._input_overflow_count

    @property
    def output_overflow_count(self) -> int:
        return self._output_overflow_count

    @property
    def virtual_midi_status(self) -> dict[str, Any]:
        status = super().virtual_midi_status
        status["running"] = self.running and (
            self._virtual_input_available or self._virtual_output_available
        )
        status["input_port"] = self._virtual_input_available
        status["output_port"] = self._virtual_output_available
        return status

    def _engine_threads(self) -> tuple[threading.Thread, ...]:
        return tuple(
            thread
            for thread in (self._input_thread, self._output_thread)
            if thread is not None
        )

    # -- device registry hooks -----------------------------------------

    def register_device(self, device: MidiDevice, channel: int | None = None) -> None:
        device._set_driver_sink(self._enqueue_device_message)
        try:
            super().register_device(device, channel)
        except Exception:
            with self._lock:
                registered = self._devices.get(device.device_id) is device
            if not registered:
                device._set_driver_sink(None)
            raise

    def unregister_device(
        self, device: MidiDevice | str, *, disconnect: bool = True
    ) -> None:
        with self._lock:
            registered = self._devices.get(self._device_id(device))
        super().unregister_device(device, disconnect=disconnect)
        if registered is not None:
            registered._set_driver_sink(None)

    # -- lifecycle ------------------------------------------------------

    def start(self) -> None:
        with self._lock:
            if self.running:
                return
            self._virtual_midi_error = None
            self._virtual_input_available = False
            self._virtual_output_available = False
            self._virtual_backend_name = None
            devices = tuple(self._devices.items())
        # Nothing queued before/while stopped survives a restart.
        self._drain(self._input_queue)
        self._drain(self._output_queue)
        self._connect_virtual_ports()
        input_thread = threading.Thread(
            target=self._input_loop, name=self.input_thread_name, daemon=True
        )
        output_thread = threading.Thread(
            target=self._output_loop, name=self.output_thread_name, daemon=True
        )
        with self._lock:
            self._input_thread = input_thread
            self._output_thread = output_thread
        input_thread.start()
        output_thread.start()
        for device_id, device in devices:
            device._set_driver_sink(self._enqueue_device_message)
            try:
                device.connect()
                self.connection_errors.pop(device_id, None)
            except DeviceConnectionError as exc:
                with self._lock:
                    self.connection_errors[device_id] = exc
                logger.warning("%s", exc)

    def stop(self) -> None:
        with self._lock:
            input_thread = self._input_thread
            output_thread = self._output_thread
        if input_thread is None and output_thread is None:
            return
        with self._lock:
            virtual_input = self._virtual_input
            self._virtual_input = None
            self._virtual_input_available = False
            # Reject new sends before the sentinel (senders drop silently,
            # like the base driver does without a virtual output).
            self._virtual_output_available = False
            devices = tuple(self._devices.values())
        # Stop feeding the input queue before the sentinel.
        MidiDevice._close_port(virtual_input, cancel_callback=True)
        for device in devices:
            device._set_driver_sink(None)
            device.disconnect()
        if input_thread is not None:
            self._input_queue.put(None)
            input_thread.join()
        if output_thread is not None:
            # Queued output is delivered before the sentinel is reached.
            self._output_queue.put(None)
            output_thread.join()
        with self._lock:
            self._input_thread = None
            self._output_thread = None
        with self._virtual_output_lock:
            virtual_output = self._virtual_output
            self._virtual_output = None
        MidiDevice._close_port(virtual_output)
        self._drain(self._input_queue)
        self._drain(self._output_queue)

    @staticmethod
    def _drain(target: queue.Queue) -> None:
        while True:
            try:
                target.get_nowait()
            except queue.Empty:
                return

    # -- ports ----------------------------------------------------------

    def _connect_virtual_ports(self) -> None:
        errors: list[str] = []
        virtual_output = None
        try:
            virtual_output = self._rtmidi.MidiOut()
            index = self._find_port_index(
                virtual_output.get_ports(), self.output_port_name, "output"
            )
            virtual_output.open_port(index)
        except Exception as exc:
            MidiDevice._close_port(virtual_output)
            virtual_output = None
            errors.append(
                f"Could not connect to loopMIDI output port "
                f"'{self.output_port_name}': {exc}"
            )
        virtual_input = None
        try:
            virtual_input = self._rtmidi.MidiIn()
            ignore_types = getattr(virtual_input, "ignore_types", None)
            if ignore_types is not None:
                ignore_types(sysex=False, timing=False)
            index = self._find_port_index(
                virtual_input.get_ports(), self.input_port_name, "input"
            )
            virtual_input.open_port(index)
            virtual_input.set_callback(self._handle_input_port_callback)
        except Exception as exc:
            MidiDevice._close_port(virtual_input, cancel_callback=True)
            virtual_input = None
            errors.append(
                f"Could not connect to loopMIDI input port "
                f"'{self.input_port_name}': {exc}"
            )
        with self._virtual_output_lock:
            self._virtual_output = virtual_output
        with self._lock:
            self._virtual_input = virtual_input
            self._virtual_input_available = virtual_input is not None
            self._virtual_output_available = virtual_output is not None
            if virtual_input is not None or virtual_output is not None:
                self._virtual_backend_name = "loopMIDI"
            self._virtual_midi_error = "; ".join(errors) if errors else None
        for error in errors:
            logger.warning("%s", error)

    @staticmethod
    def _find_port_index(ports: list[str], name: str, direction: str) -> int:
        for index, port_name in enumerate(ports):
            if _base_port_name(port_name) == name:
                return index
        raise DeviceConnectionError(f"loopMIDI {direction} port '{name}' is unavailable")

    # -- rtmidi callbacks: enqueue only --------------------------------

    def _handle_input_port_callback(self, event: Any, timestamp: float = 0.0) -> None:
        message = event[0] if isinstance(event, tuple) else event
        origin = getattr(self._send_origin, "origin", None) or ORIGIN_EXTERNAL
        self._enqueue_input((_SOURCE_INPUT_PORT, origin, message))

    def _enqueue_device_message(self, device: MidiDevice, packet: list[int]) -> None:
        self._enqueue_input((_SOURCE_DEVICE, device, packet))

    def _enqueue_input(self, item: tuple[str, Any, Any]) -> None:
        try:
            self._input_queue.put_nowait(item)
        except queue.Full:
            # Never block an rtmidi callback: drop and count.
            self._input_overflow_count += 1

    # -- output ---------------------------------------------------------

    def _send_routed_message(self, device_id: str, message: list[int]) -> None:
        # Router mirror traffic goes to physical devices only; tag it so any
        # echo of it on the Input port is never treated as external input.
        previous = getattr(self._send_origin, "origin", None)
        self._send_origin.origin = ORIGIN_ROUTER
        try:
            super()._send_routed_message(device_id, message)
        finally:
            self._send_origin.origin = previous

    def _send_virtual_message(self, message: list[int]) -> None:
        if not self._virtual_output_available:
            return
        packet = list(message)
        try:
            self._output_queue.put_nowait(packet)
            return
        except queue.Full:
            self._output_overflow_count += 1
        # Blocking wait; when called from the input thread (couplers) this
        # stalls input processing until the output thread frees space.
        # Re-checks availability so a sender never outlives stop().
        while self._virtual_output_available:
            try:
                self._output_queue.put(packet, timeout=0.05)
                return
            except queue.Full:
                continue

    def _output_loop(self) -> None:
        while True:
            message = self._output_queue.get()
            if message is None:
                return
            with self._virtual_output_lock:
                port = self._virtual_output
            if port is None:
                continue
            try:
                port.send_message(message)
            except Exception as exc:
                log_tx_failed("ORGANizer", self._virtual_endpoint_label(), message, str(exc))
                logger.exception("Could not send to virtual output port")
            else:
                log_tx("ORGANizer", self._virtual_endpoint_label(), message)

    # -- input ----------------------------------------------------------

    def _input_loop(self) -> None:
        while True:
            item = self._input_queue.get()
            if item is None:
                return
            try:
                self._handle_input_item(item)
            except Exception:
                logger.exception("Unexpected error in MIDI input thread")

    def _handle_input_item(self, item: tuple[str, Any, Any]) -> None:
        source, tag, raw = item
        try:
            packet = [int(value) for value in raw]
        except (TypeError, ValueError):
            logger.warning("Ignoring malformed MIDI input")
            return
        if not packet or any(value < 0 or value > 255 for value in packet):
            if packet:
                logger.warning("Ignoring malformed MIDI input")
            return
        if source == _SOURCE_DEVICE:
            # Keyboard fast path: map, Output port (+couplers), router mirror.
            self._dispatch_device_message(tag, packet)
        elif tag == ORIGIN_ROUTER:
            # Our own mirror traffic looped back: never confirmation or an
            # external change, so it is not dispatched (no loop).
            logger.debug("Dropping router-origin message on Input port: %s", packet)
        else:
            self._dispatch_input_port_message(packet)

    def _dispatch_device_message(self, device: MidiDevice, packet: list[int]) -> None:
        try:
            self.process_device_message(device, packet)
        except (DeviceConnectionError, MissingDeviceError):
            logger.exception("Could not process MIDI input from %s", device)
        except Exception:
            logger.exception("Unexpected error processing MIDI input")

    def _dispatch_input_port_message(self, packet: list[int]) -> None:
        log_rx(self._virtual_endpoint_label(input_side=True), "ORGANizer", packet)
        try:
            self.on_input_message(packet.copy())
        except Exception:
            logger.exception("MIDI input confirmation hook failed")
        with self._external_listener_lock:
            listeners = tuple(self._external_message_listeners)
        for listener in listeners:
            try:
                listener(packet.copy())
            except Exception:
                logger.exception("External MIDI message listener failed")
        try:
            self.process_external_message(packet)
        except DeviceConnectionError:
            logger.exception("Could not send external MIDI message")
        except Exception:
            logger.exception("Unexpected error processing external MIDI input")

    def _virtual_endpoint_label(self, input_side: bool = False) -> str:
        name = self.input_port_name if input_side else self.output_port_name
        return f'host, virtual port "{name}"'


def _noop(message: list[int]) -> None:
    return None
