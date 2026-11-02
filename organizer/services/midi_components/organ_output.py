"""Organ state output: voice/coupler messages, send thread and echo tracking."""
import logging
import queue
import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable
from typing import Any

from midi import DeviceConnectionError, MidiDevice, MidiDeviceInfo
from midi.constants import COUPLER_LOGICAL_CHANNEL, NOTE_OFF, NOTE_ON
from midi.traffic import describe_endpoint, log_rx
from organizer.models import OrganState
from organizer.services.midi_components.context import MidiContext
from organizer.services.midi_components.helpers import (
    matches_scan as _matches_scan,
)
from organizer.services.midi_components.jobs import (
    SynchronousSend as _SynchronousSend,
)

logger = logging.getLogger("organizer.services.midi_service")


class OrganOutput:
    def __init__(
        self,
        context: MidiContext,
        *,
        send_cc: Callable[[str, int, int], None],
        report_error: Callable[[str], None],
    ) -> None:
        self._ctx = context
        self._send_cc = send_cc
        self._report_error = report_error
        self._pending_voice_echoes: dict[tuple[int, int, bool], deque[float]] = (
            defaultdict(deque)
        )
        self._pending_coupler_echoes: dict[tuple[int, bool], deque[float]] = (
            defaultdict(deque)
        )
        self._send_queue: queue.Queue[
            tuple[str, int, int] | tuple[int, bool] | _SynchronousSend | None
        ] = queue.Queue()
        self._send_thread = threading.Thread(
            target=self._send_messages,
            name="ORGANizer MIDI output",
            daemon=True,
        )
        self._send_thread.start()

    @property
    def driver(self):
        return self._ctx.driver

    @property
    def _lock(self) -> threading.RLock:
        return self._ctx.lock

    @property
    def _devices(self):
        return self._ctx.devices

    @property
    def _managed_routes(self) -> set[tuple[str, str, int]]:
        return self._ctx.managed_routes

    @property
    def _manual_midi_through(self) -> bool:
        return self._ctx.manual_midi_through

    @property
    def _reported_output_failures(self) -> set[str]:
        return self._ctx.reported_output_failures

    def send_voice_state(self, voice_id: int, enabled: bool) -> None:
        if (
            not isinstance(voice_id, int)
            or isinstance(voice_id, bool)
            or not 0 <= voice_id <= 255
        ):
            raise ValueError("Voice ID must be between 0 and 255")
        self._send_queue.put((voice_id, bool(enabled)))

    def send_voice_state_and_wait(self, voice_id: int, enabled: bool) -> None:
        if (
            not isinstance(voice_id, int)
            or isinstance(voice_id, bool)
            or not 0 <= voice_id <= 255
        ):
            raise ValueError("Voice ID must be between 0 and 255")
        self._send_and_wait(
            lambda: self._send_voice_state(voice_id, bool(enabled))
        )

    def send_coupler_state_and_wait(self, note: int, enabled: bool) -> None:
        if (
            not isinstance(note, int)
            or isinstance(note, bool)
            or not 0 <= note <= 127
        ):
            raise ValueError("Coupler MIDI note must be between 0 and 127")
        self._send_and_wait(
            lambda: self._send_note_state(
                COUPLER_LOGICAL_CHANNEL, note, bool(enabled)
            )
        )

    def _apply_couplers(self, state: OrganState) -> None:
        keyboards = {item.object_id: item for item in state.keyboards}
        registered_ids = {item.device_id for item in self.driver.devices}
        channel_couplers: list[tuple[str, str, int]] = []
        legacy_routes: set[tuple[str, str, int]] = set()
        for coupler in state.couplers:
            source = keyboards.get(coupler.source_id)
            destination = keyboards.get(coupler.destination_id)
            if source is None or destination is None:
                continue
            if (
                source.device_id not in registered_ids
                or destination.device_id not in registered_ids
            ):
                continue
            if source.device_id != destination.device_id:
                legacy_routes.add(
                    (source.device_id, destination.device_id, coupler.octave_shift)
                )
            if coupler.is_enabled:
                channel_couplers.append(
                    (source.device_id, destination.device_id, coupler.octave_shift)
                )

        for route in list(self.driver.router.routes):
            identity = (route.source_id, route.destination_id, route.octave_shift)
            if identity in self._managed_routes or identity in legacy_routes:
                self.driver.router.remove_route(route)
        self._managed_routes.clear()
        self.driver.set_channel_couplers(channel_couplers)
        self.driver.set_midi_through(self._manual_midi_through)

    def _wait_for_message(
        self, cancel_event: threading.Event, *, message_kind: str
    ) -> tuple[MidiDeviceInfo, list[int]] | None:
        infos = self.driver.available_devices()
        detected: queue.Queue[tuple[MidiDeviceInfo, list[int]]] = queue.Queue(
            maxsize=1
        )
        ports: list[Any] = []
        remove_listeners: list[Callable[[], None]] = []

        with self._lock:
            registered_devices = self._devices.copy()

        def record_message(endpoint: MidiDeviceInfo, message: list[int]) -> None:
            if cancel_event.is_set() or not _matches_scan(message, message_kind):
                return

            try:
                detected.put_nowait((endpoint, message.copy()))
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
                logger.warning("Ignoring malformed MIDI scan message")
                return
            log_rx(
                describe_endpoint(
                    endpoint.name, endpoint.device_id, endpoint.input_name
                ),
                "ORGANizer (scan)",
                packet,
            )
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
                        logger.exception(
                            "Could not register MIDI listener for %s",
                            info.input_name,
                        )
                    continue

                midi_in = None

                try:
                    midi_in = self.driver._rtmidi.MidiIn()
                    names = midi_in.get_ports()

                    if (info.input_port >= len(names) or names[info.input_port] != info.input_name):
                        continue

                    if cancel_event.is_set():
                        return None

                    midi_in.open_port(info.input_port)
                    ports.append(midi_in)
                    midi_in.set_callback(
                        lambda event, timestamp=0.0, endpoint=info: on_message(
                            event, timestamp, endpoint=endpoint
                        )
                    )

                except Exception:
                    logger.exception(
                        "Could not open MIDI input port '%s' (device_id=%s, port=%s)",
                        info.input_name,
                        info.device_id,
                        info.input_port,
                    )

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
                    logger.exception("Could not remove MIDI message listener")

            for midi_in in ports:
                try:
                    MidiDevice._close_port(midi_in, cancel_callback=True)
                except Exception:
                    logger.exception("Could not close MIDI input port")


    def _send_messages(self) -> None:
        while True:
            request = self._send_queue.get()
            if request is None:
                return
            if isinstance(request, _SynchronousSend):
                try:
                    request.operation()
                except Exception as exc:
                    logger.exception("Could not send MIDI message")
                    request.error = exc
                    self._report_error(str(exc))
                finally:
                    request.completed.set()
                continue
            try:
                if isinstance(request[0], str):
                    device_id, cc, value = request
                    self._send_cc(device_id, cc, value)
                else:
                    voice_id, enabled = request
                    self._send_voice_state(voice_id, enabled)
            except Exception as exc:
                if isinstance(exc, DeviceConnectionError) and isinstance(
                    request, tuple
                ) and isinstance(request[0], str):
                    device_id = request[0]
                    if device_id not in self._reported_output_failures:
                        logger.warning(
                            "MIDI output for '%s' is unavailable: %s",
                            device_id,
                            exc,
                        )
                        self._reported_output_failures.add(device_id)
                else:
                    logger.exception("Could not send MIDI message")
                # self.error_occurred.emit(str(exc))

    def _send_and_wait(self, operation: Callable[[], None]) -> None:
        if not self._send_thread.is_alive():
            raise RuntimeError("MIDI output thread is not running")
        request = _SynchronousSend(operation)
        self._send_queue.put(request)
        request.completed.wait()
        if request.error is not None:
            if isinstance(
                request.error, (ValueError, OSError, RuntimeError)
            ):
                raise request.error
            raise RuntimeError(
                f"Could not send MIDI message: {request.error}"
            ) from request.error

    def _send_voice_state(self, voice_id: int, enabled: bool) -> None:
        if not self.driver.virtual_output_available:
            raise DeviceConnectionError(
                "ORGANizer Virtual MIDI output is unavailable"
            )
        channel = 14 + voice_id // 128
        note = voice_id % 128
        command = NOTE_ON if enabled else NOTE_OFF
        velocity = 100 if enabled else 0
        message = [command | (channel - 1), note, velocity]
        echo_key = (channel, note, enabled)
        with self._lock:
            self._prune_pending_voice_echoes(time.monotonic())
            self._pending_voice_echoes[echo_key].append(
                time.monotonic() + 2.0
            )
        try:
            self.driver.send_virtual_message(message)
        except Exception:
            with self._lock:
                pending = self._pending_voice_echoes[echo_key]
                pending.pop()
                if not pending:
                    self._pending_voice_echoes.pop(echo_key, None)
            raise

    def _send_note_state(
        self, logical_channel: int, note: int, enabled: bool
    ) -> None:
        if not self.driver.virtual_output_available:
            raise DeviceConnectionError(
                "ORGANizer Virtual MIDI output is unavailable"
            )
        command = NOTE_ON if enabled else NOTE_OFF
        velocity = 100 if enabled else 0
        message = [command | (logical_channel - 1), note, velocity]
        echo_key = (note, enabled)
        if logical_channel == COUPLER_LOGICAL_CHANNEL:
            with self._lock:
                self._prune_pending_coupler_echoes(time.monotonic())
                self._pending_coupler_echoes[echo_key].append(
                    time.monotonic() + 2.0
                )
        try:
            self.driver.send_virtual_message(message)
        except Exception:
            if logical_channel == COUPLER_LOGICAL_CHANNEL:
                with self._lock:
                    pending = self._pending_coupler_echoes[echo_key]
                    pending.pop()
                    if not pending:
                        self._pending_coupler_echoes.pop(echo_key, None)
            raise

    def _consume_coupler_echo(self, note: int, enabled: bool) -> bool:
        echo_key = (note, enabled)
        now = time.monotonic()
        with self._lock:
            self._prune_pending_coupler_echoes(now)
            pending = self._pending_coupler_echoes.get(echo_key)
            if pending is None:
                return False
            pending.popleft()
            if not pending:
                self._pending_coupler_echoes.pop(echo_key, None)
            return True

    def _prune_pending_coupler_echoes(self, now: float) -> None:
        for echo_key, pending in tuple(self._pending_coupler_echoes.items()):
            while pending and pending[0] <= now:
                pending.popleft()
            if not pending:
                self._pending_coupler_echoes.pop(echo_key, None)

    def _consume_voice_echo(
        self, channel: int, note: int, enabled: bool
    ) -> bool:
        echo_key = (channel, note, enabled)
        now = time.monotonic()
        with self._lock:
            self._prune_pending_voice_echoes(now)
            pending = self._pending_voice_echoes.get(echo_key)
            if pending is None:
                return False
            pending.popleft()
            if not pending:
                self._pending_voice_echoes.pop(echo_key, None)
            return True

    def _prune_pending_voice_echoes(self, now: float) -> None:
        for echo_key, pending in tuple(self._pending_voice_echoes.items()):
            while pending and pending[0] <= now:
                pending.popleft()
            if not pending:
                self._pending_voice_echoes.pop(echo_key, None)
