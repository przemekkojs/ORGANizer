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
import time
from typing import Any, Callable, Iterable

from midi.confirmation import (
    Apply,
    ConfirmationTracker,
    ConfirmerId,
    External,
    FifoPolicy,
    LastValueWinsPolicy,
    Outcome,
    PendingPolicy,
    Timeout,
)
from midi.device import MidiDevice
from midi.messages import ControlKey, decode, encode_cc, encode_note
from midi.driver import MidiDriver
from midi.exceptions import DeviceConnectionError, MissingDeviceError
from midi.traffic import log_rx, log_tx, log_tx_failed

logger = logging.getLogger(__name__)

DEFAULT_INPUT_PORT_NAME = "ORGANizer-Input"
DEFAULT_OUTPUT_PORT_NAME = "ORGANizer-Output"
DEFAULT_QUEUE_SIZE = 10000
DEFAULT_CONFIRMATION_TIMEOUT = 1.0
HOST_CONFIRMER: ConfirmerId = "host"

_SOURCE_DEVICE = "device"
_SOURCE_INPUT_PORT = "input_port"
_SOURCE_CALLBACK = "callback"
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
        confirmation_timeout: float = DEFAULT_CONFIRMATION_TIMEOUT,
        clock: Callable[[], float] | None = None,
        **kwargs: Any,
    ) -> None:
        # Set before the base constructor: it loads (and may migrate) config.
        self.input_port_name = input_port_name
        self.output_port_name = output_port_name
        self._input_queue: queue.Queue[tuple[str, Any, list[int]] | None] = (
            queue.Queue(maxsize=input_queue_size)
        )
        self._output_queue: queue.Queue[
            tuple[list[int], Callable[[str], None] | None] | None
        ] = queue.Queue(
            maxsize=output_queue_size
        )
        # False: the two host ports are never opened (no external program).
        self.host_enabled = True
        self._host_lock = threading.Lock()
        # True: device input only reaches listeners (a setup wizard is open).
        self.input_capture = False
        self._input_overflow_count = 0
        self._output_overflow_count = 0
        # Counters are bumped from rtmidi, input and caller threads.
        self._counter_lock = threading.Lock()
        self._input_thread: threading.Thread | None = None
        self._output_thread: threading.Thread | None = None
        self.input_thread_name = "MidiCommunicationDriver-Input"
        self.output_thread_name = "MidiCommunicationDriver-Output"
        # Confirmation hook: called on the input thread for every external
        # message on the Input port, before process_external_message. A
        # truthy return means the message was a confirmed control and is not
        # forwarded by process_external_message.
        self.on_input_message: Callable[[list[int]], Any] = self._confirm_from_host
        self._clock: Callable[[], float] = clock or time.monotonic
        self._origin_lock = threading.Lock()
        # key -> [(value, device)]: devices owed the confirmation of their own
        # request, sent once the change is applied.
        self._origin_replies: dict[ControlKey, list[tuple[int, ConfirmerId]]] = {}
        self._confirm_lock = threading.Lock()
        self._timer_condition = threading.Condition(self._confirm_lock)
        self._timer_stop = False
        self._timer_thread: threading.Thread | None = None
        self.timer_thread_name = "MidiCommunicationDriver-Timer"
        self._tracker = ConfirmationTracker(
            _policy_for, self._clock, confirmation_timeout
        )
        self._confirmer_resolver: Callable[[ControlKey], set[ConfirmerId]] = (
            lambda key: set()
        )
        self._unawaited_resolver: Callable[[ControlKey], set[ConfirmerId]] = (
            lambda key: set()
        )
        self._on_apply: Callable[[ControlKey, int], None] = _ignore
        self._on_timeout: Callable[[ControlKey, int], None] = _ignore
        self._on_external: Callable[[ControlKey, int], None] = _ignore
        self._on_error: Callable[[str], None] = _ignore
        self._press_interceptor: Callable[[ControlKey, int, ConfirmerId], bool] = (
            lambda key, value, device: False
        )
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
            for thread in (self._input_thread, self._output_thread, self._timer_thread)
            if thread is not None
        )

    # -- device registry hooks -----------------------------------------

    def register_device(self, device: MidiDevice, channel: int | None = None) -> None:
        device._set_driver_sink(self._enqueue_device_message)
        device._set_connection_listener(self._on_device_connection_change)
        try:
            super().register_device(device, channel)
        except Exception:
            with self._lock:
                registered = self._devices.get(device.device_id) is device
            if not registered:
                device._set_driver_sink(None)
                device._set_connection_listener(None)
            raise

    def unregister_device(
        self, device: MidiDevice | str, *, disconnect: bool = True
    ) -> None:
        with self._lock:
            registered = self._devices.get(self._device_id(device))
        super().unregister_device(device, disconnect=disconnect)
        if registered is not None:
            registered._set_driver_sink(None)
            registered._set_connection_listener(None)
            self.drop_confirmer(registered.device_id)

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
        with self._host_lock:
            if self.host_enabled:
                self._connect_virtual_ports()
        input_thread = threading.Thread(
            target=self._input_loop, name=self.input_thread_name, daemon=True
        )
        output_thread = threading.Thread(
            target=self._output_loop, name=self.output_thread_name, daemon=True
        )
        timer_thread = threading.Thread(
            target=self._timer_loop, name=self.timer_thread_name, daemon=True
        )
        with self._confirm_lock:
            self._timer_stop = False
        with self._lock:
            self._input_thread = input_thread
            self._output_thread = output_thread
            self._timer_thread = timer_thread
        input_thread.start()
        output_thread.start()
        timer_thread.start()
        for device_id, device in devices:
            device._set_driver_sink(self._enqueue_device_message)
            device._set_connection_listener(self._on_device_connection_change)
            try:
                device.connect()
                self.connection_errors.pop(device_id, None)
            except DeviceConnectionError as exc:
                with self._lock:
                    self.connection_errors[device_id] = exc
                # LOG: logger.warning("%s", exc)

    def stop(self) -> None:
        with self._lock:
            input_thread = self._input_thread
            output_thread = self._output_thread
            timer_thread = self._timer_thread
        if input_thread is None and output_thread is None:
            return
        if timer_thread is not None:
            with self._timer_condition:
                self._timer_stop = True
                self._timer_condition.notify_all()
            if timer_thread is not threading.current_thread():
                timer_thread.join()
        with self._lock:
            self._note_holds.clear()
            self._collect_unison()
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
            device._set_connection_listener(None)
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
            self._timer_thread = None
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

    def set_host_enabled(self, enabled: bool) -> bool:
        """Use the host ports or not; a running driver opens or closes them at
        once. True when the setting changed."""
        enabled = bool(enabled)
        with self._host_lock:
            if enabled == self.host_enabled:
                return False
            self.host_enabled = enabled
            if not enabled:
                self._close_virtual_ports()
            elif self.running:
                self._connect_virtual_ports()
        return True

    def _close_virtual_ports(self) -> None:
        with self._lock:
            virtual_input = self._virtual_input
            self._virtual_input = None
            self._virtual_input_available = False
            self._virtual_output_available = False
            self._virtual_backend_name = None
            self._virtual_midi_error = None
        MidiDevice._close_port(virtual_input, cancel_callback=True)
        with self._virtual_output_lock:
            virtual_output = self._virtual_output
            self._virtual_output = None
        MidiDevice._close_port(virtual_output)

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
            # LOG: logger.warning("%s", error)
            pass  # LOG: placeholder

    @staticmethod
    def _find_port_index(ports: list[str], name: str, direction: str) -> int:
        for index, port_name in enumerate(ports):
            if _base_port_name(port_name) == name:
                return index
        raise DeviceConnectionError(f"loopMIDI {direction} port '{name}' is unavailable")

    # -- rtmidi callbacks: enqueue only --------------------------------

    def _handle_input_port_callback(self, event: Any, timestamp: float = 0.0) -> None:
        message = event[0] if isinstance(event, tuple) else event
        self._enqueue_input((_SOURCE_INPUT_PORT, None, message))

    def _enqueue_device_message(self, device: MidiDevice, packet: list[int]) -> None:
        self._enqueue_input((_SOURCE_DEVICE, device, packet))

    def _enqueue_input(self, item: tuple[str, Any, Any]) -> None:
        try:
            self._input_queue.put_nowait(item)
        except queue.Full:
            # Never block an rtmidi callback: drop and count.
            with self._counter_lock:
                self._input_overflow_count += 1

    # -- output ---------------------------------------------------------

    def _send_virtual_message(
        self,
        message: list[int],
        on_failure: Callable[[str], None] | None = None,
    ) -> None:
        """Queue ``message`` for the Output port.

        ``on_failure`` (if given) is called with a reason when the message is
        dropped or the port send fails in the output thread.
        """
        if not self._virtual_output_available:
            if on_failure is not None:
                on_failure(f"loopMIDI output port '{self.output_port_name}' is unavailable")
            return
        item = (list(message), on_failure, None)
        try:
            self._output_queue.put_nowait(item)
            return
        except queue.Full:
            with self._counter_lock:
                self._output_overflow_count += 1
        # Blocking wait; when called from the input thread (couplers) this
        # stalls input processing until the output thread frees space.
        # Re-checks availability so a sender never outlives stop().
        while self._virtual_output_available:
            try:
                self._output_queue.put(item, timeout=0.05)
                return
            except queue.Full:
                continue
        if on_failure is not None:
            on_failure("message dropped: output port closed while queue was full")

    def _send_device_message(
        self,
        device: MidiDevice,
        message: list[int],
        on_failure: Callable[[str], None],
    ) -> None:
        """Queue a device send on the output thread, so every send (host or
        device; request, forward or rollback) keeps one order per key."""
        output_thread = self._output_thread
        if output_thread is None or not output_thread.is_alive():
            self._deliver_to_device(device, message, on_failure)
            return
        item = (list(message), on_failure, device)
        try:
            self._output_queue.put_nowait(item)
        except queue.Full:
            with self._counter_lock:
                self._output_overflow_count += 1
            self._output_queue.put(item)

    @staticmethod
    def _deliver_to_device(
        device: MidiDevice, message: list[int], on_failure: Callable[[str], None]
    ) -> None:
        if not device.output_connected:
            _run_callback(on_failure, f"MIDI device '{device.device_id}' output is unavailable")
            return
        try:
            device.send_message(message)
        except Exception as exc:
            _run_callback(
                on_failure, f"could not send to MIDI device '{device.device_id}': {exc}"
            )

    def _output_loop(self) -> None:
        while True:
            item = self._output_queue.get()
            if item is None:
                return
            message, on_failure, device = item
            if device is not None:
                self._deliver_to_device(device, message, on_failure)
                continue
            with self._virtual_output_lock:
                port = self._virtual_output
            if port is None:
                if on_failure is not None:
                    _run_callback(on_failure, "output port closed")
                continue
            try:
                port.send_message(message)
            except Exception as exc:
                # LOG: log_tx_failed("ORGANizer", self._virtual_endpoint_label(), message, str(exc))
                # LOG: logger.exception("Could not send to virtual output port")
                if on_failure is not None:
                    _run_callback(on_failure, str(exc))
            else:
                # LOG: log_tx("ORGANizer", self._virtual_endpoint_label(), message)
                pass  # LOG: placeholder

    # -- input ----------------------------------------------------------

    def _input_loop(self) -> None:
        while True:
            item = self._input_queue.get()
            if item is None:
                return
            try:
                self._handle_input_item(item)
            except Exception:
                # LOG: logger.exception("Unexpected error in MIDI input thread")
                pass  # LOG: placeholder

    def _handle_input_item(self, item: tuple[str, Any, Any]) -> None:
        source, device, raw = item
        if source == _SOURCE_CALLBACK:
            _run_callback(device, *raw)
            return
        try:
            packet = [int(value) for value in raw]
        except (TypeError, ValueError):
            # LOG: logger.warning("Ignoring malformed MIDI input")
            return
        if not packet or any(value < 0 or value > 255 for value in packet):
            if packet:
                # LOG: logger.warning("Ignoring malformed MIDI input")
                pass  # LOG: placeholder
            return
        if source == _SOURCE_DEVICE:
            # Keyboard fast path: map, Output port (+couplers), router mirror.
            # Router mirror traffic (origin "router") is sent by the router
            # straight to physical device outputs only; it never enters the
            # Input queue and the Output port is never read, so it can never
            # reach on_input_message. Loops are excluded by construction.
            self._dispatch_device_message(device, packet)
        else:
            self._dispatch_input_port_message(packet)

    def _dispatch_device_message(self, device: MidiDevice, packet: list[int]) -> None:
        device._notify_received(packet)
        if self.input_capture and not (
            packet[0] & 0xF0 == 0x80
            or packet[0] & 0xF0 == 0x90 and packet[-1] == 0
        ):
            return  # a note off still passes: nothing may stick
        try:
            if self._confirm_from_device(device, packet):
                return
        except Exception:
            # LOG: logger.exception("MIDI device confirmation failed")
            pass  # LOG: placeholder
        try:
            self.process_device_message(device, packet)
        except (DeviceConnectionError, MissingDeviceError):
            # LOG: logger.exception("Could not process MIDI input from %s", device)
            pass  # LOG: placeholder
        except Exception:
            # LOG: logger.exception("Unexpected error processing MIDI input")
            pass  # LOG: placeholder

    def _dispatch_input_port_message(self, packet: list[int]) -> None:
        # LOG: log_rx(self._virtual_endpoint_label(input_side=True), "ORGANizer", packet)
        handled = False
        try:
            handled = bool(self.on_input_message(packet.copy()))
        except Exception:
            # LOG: logger.exception("MIDI input confirmation hook failed")
            pass  # LOG: placeholder
        with self._external_listener_lock:
            listeners = tuple(self._external_message_listeners)
        for listener in listeners:
            try:
                listener(packet.copy())
            except Exception:
                # LOG: logger.exception("External MIDI message listener failed")
                pass  # LOG: placeholder
        if handled:
            # Confirmed control: forwarding to devices is the confirmation
            # layer's job (External.forward_to), not keyboard routing.
            return
        try:
            self.process_external_message(packet)
        except DeviceConnectionError:
            # LOG: logger.exception("Could not send external MIDI message")
            pass  # LOG: placeholder
        except Exception:
            # LOG: logger.exception("Unexpected error processing external MIDI input")
            pass  # LOG: placeholder

    def _virtual_endpoint_names(self) -> set[str]:
        return {self.input_port_name, self.output_port_name}

    def _virtual_endpoint_label(self, input_side: bool = False) -> str:
        name = self.input_port_name if input_side else self.output_port_name
        return f'host, virtual port "{name}"'

    # -- confirmation ---------------------------------------------------

    def set_control_confirmers(
        self, resolver: Callable[[ControlKey], set[ConfirmerId]]
    ) -> None:
        """``resolver`` is called from engine threads; it must be thread-safe."""
        self._confirmer_resolver = resolver

    def set_unawaited_confirmers(
        self, resolver: Callable[[ControlKey], set[ConfirmerId]]
    ) -> None:
        """Confirmers (a subset of the key's confirmers) that are sent the
        change but not awaited; their echo is absorbed. Thread-safe, like the
        confirmer resolver."""
        self._unawaited_resolver = resolver

    def set_press_interceptor(
        self, interceptor: Callable[[ControlKey, int, ConfirmerId], bool]
    ) -> None:
        """Let the caller claim a confirming device's press before it becomes
        a request. A truthy return means it was handled (nothing is sent or
        awaited). Runs on the input thread, like the confirmer resolver."""
        self._press_interceptor = interceptor

    def set_callbacks(
        self,
        on_apply: Callable[[ControlKey, int], None],
        on_timeout: Callable[[ControlKey, int], None],
        on_external: Callable[[ControlKey, int], None],
        on_error: Callable[[str], None],
    ) -> None:
        self._on_apply = on_apply
        self._on_timeout = on_timeout
        self._on_external = on_external
        self._on_error = on_error

    def request_change(
        self,
        key: ControlKey,
        value: int,
        previous: int | None,
        origin: ConfirmerId | None = None,
    ) -> None:
        """Send ``value`` to every confirmer of ``key`` and await mirrors.

        ``origin`` is a device that itself pressed the control: its press
        counts as its confirmation (it is not awaited, and an echo of the
        message sent back to it is absorbed).

        Calls for the same key must come from a single thread: concurrent
        calls may register pendings and send messages in different orders.
        """
        confirmers = set(self._confirmer_resolver(key))
        unawaited = set(self._unawaited_resolver(key)) & confirmers
        if HOST_CONFIRMER in unawaited and not (
            self._virtual_output_available and self._virtual_input_available
        ):
            # Not awaited, so a missing host is not an error: model-only.
            confirmers.discard(HOST_CONFIRMER)
            unawaited.discard(HOST_CONFIRMER)
        if HOST_CONFIRMER in confirmers and HOST_CONFIRMER not in unawaited:
            missing = [
                name
                for name, available in (
                    (self.output_port_name, self._virtual_output_available),
                    (self.input_port_name, self._virtual_input_available),
                )
                if not available
            ]
            if missing:
                self._post_callback(
                    self._on_error,
                    f"Cannot change {_describe(key)}: loopMIDI port(s) "
                    f"{', '.join(repr(n) for n in missing)} unavailable",
                )
                return
        with self._lock:
            devices = {
                c: self._devices.get(c) for c in confirmers if c != HOST_CONFIRMER
            }
        targets: list[ConfirmerId] = []
        awaiting: set[ConfirmerId] = set()
        for confirmer in confirmers:
            if confirmer == HOST_CONFIRMER:
                targets.append(confirmer)
                if confirmer not in unawaited:
                    awaiting.add(confirmer)
                continue
            device = devices.get(confirmer)
            if device is None or not device.output_connected:
                continue  # unavailable confirmer drops out
            targets.append(confirmer)
            if device.input_connected and confirmer not in unawaited:
                awaiting.add(confirmer)
        if HOST_CONFIRMER in unawaited:
            awaiting.discard(HOST_CONFIRMER)
        originated = origin is not None and origin in awaiting
        if originated:
            awaiting.discard(origin)
        with self._timer_condition:
            pending = self._tracker.request(key, value, previous, awaiting)
            if pending is not None and originated:
                pending.confirmed.add(origin)
            if unawaited:
                self._tracker.expect_echo(key, value, set(unawaited))
            self._timer_condition.notify_all()
        if originated:
            # The requesting device is told last: only once every other
            # confirmer has mirrored the value (see _reply_to_origin).
            targets = [target for target in targets if target != origin]
            with self._origin_lock:
                self._origin_replies.setdefault(key, []).append((value, origin))
        if pending is None:
            self._post_callback(self._on_apply, key, value)
            self._post_callback(self._reply_to_origin, key, value)
        message = _encode(key, value)
        failed: list[str] = []
        for confirmer in targets:
            error = self._send_to_confirmer(confirmer, message)
            if error is not None:
                failed.append(confirmer)
                # LOG: logger.warning("%s", error)
                self._post_callback(self._on_error, error)
        for confirmer in failed:
            if confirmer != HOST_CONFIRMER:
                self.drop_confirmer(confirmer)

    def send_unconfirmed(
        self, key: ControlKey, value: int, confirmers: set[ConfirmerId]
    ) -> None:
        """Send ``value`` to ``confirmers`` with no confirmation round; their
        echoes are absorbed (best effort, like a rollback)."""
        self._send_unconfirmed(key, value, set(confirmers), "notification")

    def panic(
        self,
        controls: Iterable[tuple[ControlKey, int]] = (),
        raw: Iterable[list[int]] = (),
        *,
        release_holds: bool = False,
        include_host: bool = True,
    ) -> None:
        """Emergency silence: drop queued output and every pending request
        (no timeout, no rollback), then send ``controls`` (to the host and the
        control's confirmers, echoes absorbed) and ``raw`` messages (to the
        host and every device with an output), all unconfirmed. With
        ``include_host=False`` neither goes to the host (its ports are down)."""
        controls = list(controls)
        raw = [list(message) for message in raw]
        self._drain(self._output_queue)
        with self._timer_condition:
            self._tracker.clear()
            self._timer_condition.notify_all()
        with self._origin_lock:
            self._origin_replies.clear()
        for key, value in controls:
            confirmers = set(self._confirmer_resolver(key)) | {HOST_CONFIRMER}
            if not include_host:
                confirmers.discard(HOST_CONFIRMER)
            self._send_unconfirmed(key, value, confirmers, "panic")
        if raw:
            with self._lock:
                device_ids = list(self._devices)
            hosts = (HOST_CONFIRMER,) if include_host else ()
            for message in raw:
                for target in (*hosts, *device_ids):
                    self._send_to_confirmer(target, message, _ignore)
        if release_holds:
            with self._lock:
                self._note_holds.clear()
                self._collect_unison()
            self._flush_unison()

    def flush_controls(
        self, items: Iterable[tuple[ControlKey, int, int | None]]
    ) -> None:
        for key, value, previous in items:
            self.request_change(key, value, previous)

    def _on_device_connection_change(self, device: MidiDevice) -> None:
        # A device without an input can no longer confirm.
        if not device.input_connected:
            self.drop_confirmer(device.device_id)

    def drop_confirmer(self, confirmer: ConfirmerId) -> None:
        """A device became unavailable; the host is never dropped."""
        if confirmer == HOST_CONFIRMER:
            return
        with self._confirm_lock:
            outcomes = self._tracker.drop_confirmer(confirmer)
        if outcomes:
            self._post_callback(self._handle_outcomes, outcomes)

    def _confirm_from_host(self, packet: list[int]) -> bool:
        return self._confirm(HOST_CONFIRMER, packet)

    def _confirm_from_device(self, device: MidiDevice, packet: list[int]) -> bool:
        # Controller (CC) routes are keyed on the device's logical channel,
        # while the device speaks its own physical one (the mapping
        # process_device_message applies). Note assignments are configured on
        # the physical channel, so they stay as received.
        if packet[0] & 0xF0 == 0xB0:
            try:
                with self._lock:
                    packet = self._map_to_logical(device.device_id, packet)
            except Exception:
                # LOG: logger.debug("No channel mapping for %s", device.device_id)
                pass  # LOG: placeholder
        return self._confirm(device.device_id, packet)

    def _confirm(self, confirmer: ConfirmerId, packet: list[int]) -> bool:
        """Runs on the input thread; returns True when ``packet`` is a control."""
        decoded = decode(packet)
        if decoded is None:
            return False
        key, value = decoded
        confirmers = set(self._confirmer_resolver(key))
        if confirmer not in confirmers:
            return False
        with self._confirm_lock:
            outcomes = self._tracker.confirm(confirmer, key, value, confirmers)
        if (
            confirmer != HOST_CONFIRMER
            and len(outcomes) == 1
            and isinstance(outcomes[0], External)
        ):
            # A physical controller that confirms this control (it has a MIDI
            # OUT) was operated: that is a change request, applied only once
            # every confirmer -- the host and the device's own mirror --
            # confirms. A rejected button press reverts the device (a CC has
            # no meaningful previous value).
            if self._press_interceptor(key, value, confirmer):
                return True
            previous = None if key.kind == "cc" else 1 - value
            self.request_change(key, value, previous, origin=confirmer)
            return True
        self._handle_outcomes(outcomes)
        return True

    def _handle_outcomes(self, outcomes: list[Outcome]) -> None:
        """Runs on an engine thread, outside the engine lock."""
        for outcome in outcomes:
            if isinstance(outcome, Apply):
                _run_callback(self._on_apply, outcome.key, outcome.value)
                self._reply_to_origin(outcome.key, outcome.value)
            elif isinstance(outcome, External):
                self._send_unconfirmed(
                    outcome.key, outcome.value, outcome.forward_to, "forward"
                )
                _run_callback(self._on_external, outcome.key, outcome.value)
            elif isinstance(outcome, Timeout):
                self._take_origin_reply(outcome.key, outcome.value)
                by_value: dict[int, set[ConfirmerId]] = {}
                for confirmer, value in outcome.rollback_to.items():
                    by_value.setdefault(value, set()).add(confirmer)
                for value, confirmers in by_value.items():
                    self._send_unconfirmed(outcome.key, value, confirmers, "rollback")
                _run_callback(self._on_timeout, outcome.key, outcome.value)

    def _take_origin_reply(self, key: ControlKey, value: int) -> ConfirmerId | None:
        """Pop the device waiting for ``value`` of ``key`` (older entries that
        were superseded without an outcome are dropped with it)."""
        with self._origin_lock:
            entries = self._origin_replies.get(key)
            if not entries:
                return None
            for index, (pending_value, origin) in enumerate(entries):
                if pending_value == value:
                    del entries[: index + 1]
                    if not entries:
                        del self._origin_replies[key]
                    return origin
        return None

    def _reply_to_origin(self, key: ControlKey, value: int) -> None:
        """The change was applied: send it to the device that requested it."""
        origin = self._take_origin_reply(key, value)
        if origin is not None:
            self._send_unconfirmed(key, value, {origin}, "confirmation")

    def _send_unconfirmed(
        self,
        key: ControlKey,
        value: int,
        confirmers: set[ConfirmerId],
        purpose: str,
    ) -> None:
        """Best-effort send without a confirmation round; echoes are absorbed."""
        if not confirmers:
            return
        with self._timer_condition:
            self._tracker.expect_echo(key, value, set(confirmers))
            # The echo has its own deadline; the timer may be idle or waiting
            # on a later one.
            self._timer_condition.notify_all()
        message = _encode(key, value)

        def report(error: str) -> None:
            text = f"MIDI {purpose} of {_describe(key)} failed: {error}"
            # LOG: logger.warning("%s", text)
            self._post_callback(self._on_error, text)

        for confirmer in sorted(confirmers):
            error = self._send_to_confirmer(confirmer, message, report)
            if error is not None:
                report(error)

    def _send_to_confirmer(
        self,
        confirmer: ConfirmerId,
        message: list[int],
        on_host_failure: Callable[[str], None] | None = None,
    ) -> str | None:
        """Return an error found while sending, or None. A host send that
        fails later in the output thread is reported to ``on_host_failure``."""
        if confirmer == HOST_CONFIRMER:
            if not self._virtual_output_available:
                return f"loopMIDI output port '{self.output_port_name}' is unavailable"
            self._send_virtual_message(message, on_host_failure)
            return None
        with self._lock:
            device = self._devices.get(confirmer)
            if device is not None and message[0] & 0xF0 == 0xB0:
                try:
                    message = self._map_to_physical(confirmer, message, None)
                except Exception:
                    # LOG: logger.debug("No channel mapping for %s", confirmer)
                    pass  # LOG: placeholder
        if device is None or not device.output_connected:
            return f"MIDI device '{confirmer}' output is unavailable"

        def failed(error: str) -> None:
            # Reported from the output thread: the device drops out.
            # LOG: logger.warning("%s", error)
            if on_host_failure is not None:
                on_host_failure(error)
            else:
                self._post_callback(self._on_error, error)
            self.drop_confirmer(confirmer)

        self._send_device_message(device, message, failed)
        return None

    def _post_callback(self, callback: Callable[..., Any], *args: Any) -> None:
        """Run ``callback`` on the input thread (inline when not running)."""
        thread = self._input_thread
        if thread is not None and thread.is_alive():
            if threading.current_thread() is thread:
                _run_callback(callback, *args)
                return
            try:
                self._input_queue.put((_SOURCE_CALLBACK, callback, args), timeout=1.0)
                return
            except queue.Full:
                with self._counter_lock:
                    self._input_overflow_count += 1
        _run_callback(callback, *args)

    def _notify_timer(self) -> None:
        with self._timer_condition:
            self._timer_condition.notify_all()

    def _timer_loop(self) -> None:
        while True:
            with self._timer_condition:
                outcomes: list[Outcome] = []
                while not self._timer_stop:
                    deadline = self._tracker.next_deadline()
                    now = self._clock()
                    if deadline is not None and deadline <= now:
                        outcomes = self._tracker.expire()
                        break
                    self._timer_condition.wait(
                        None if deadline is None else deadline - now
                    )
                if self._timer_stop:
                    return
            try:
                self._handle_outcomes(outcomes)
            except Exception:
                # LOG: logger.exception("Unexpected error in MIDI confirmation timer")
                pass  # LOG: placeholder


def _policy_for(key: ControlKey) -> PendingPolicy:
    return LastValueWinsPolicy() if key.kind == "cc" else FifoPolicy()


def _encode(key: ControlKey, value: int) -> list[int]:
    if key.kind == "cc":
        return encode_cc(key.channel, key.number, value)
    return encode_note(key.channel, key.number, bool(value))


def _describe(key: ControlKey) -> str:
    return f"{key.kind} {key.number} on channel {key.channel}"


def _run_callback(callback: Callable[..., Any], *args: Any) -> None:
    try:
        callback(*args)
    except Exception:
        # LOG: logger.exception("MIDI engine callback failed")
        pass  # LOG: placeholder


def _ignore(*args: Any) -> None:
    return None
