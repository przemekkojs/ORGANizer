import logging
import queue
import threading
import time
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot

from midi import DeviceConnectionError, MidiDevice, MidiDeviceInfo, MidiDriver
from midi.exceptions import (
    InvalidChannelAssignment,
    MissingDeviceError,
    RoutingError,
    VirtualMidiPortError,
)
from organizer.models import OrganState
from organizer.services.organ_service import OrganService

logger = logging.getLogger(__name__)


class _TaskSignals(QObject):
    completed = Signal(str, object, object)
    progress = Signal(str)


class _Task(QRunnable):
    def __init__(
        self,
        kind: str,
        operation: Callable[[], Any],
        signals: _TaskSignals,
    ) -> None:
        super().__init__()
        self.kind = kind
        self.operation = operation
        self.signals = signals

    @Slot()
    def run(self) -> None:
        result = None
        error = None
        try:
            result = self.operation()
        except Exception as exc:
            logger.exception("MIDI background operation failed")
            error = str(exc)
        self.signals.completed.emit(self.kind, result, error)


class MidiService(QObject):
    scan_state_changed = Signal(bool, str)
    devices_changed = Signal()
    device_detected = Signal(object)
    message_received = Signal(str, object)
    error_occurred = Signal(str)
    status_changed = Signal(str)

    def __init__(
        self, organ_service: OrganService, *, rtmidi_module: Any = None
    ) -> None:
        super().__init__()
        self.organ_service = organ_service
        self.driver = MidiDriver(
            config_path=organ_service.config_path.parent / "midi-backend.json"
            if organ_service.config_path is not None
            else None,
            rtmidi_module=rtmidi_module,
        )
        self._pool = QThreadPool.globalInstance()
        self._busy_kind: str | None = None
        self._lock = threading.RLock()
        self._auto_scan_cancel: threading.Event | None = None
        self._infos = organ_service.device_infos.copy()
        self._devices: dict[str, MidiDevice] = {}
        self._available_ids: set[str] = set()
        self._managed_routes: set[tuple[str, str, int]] = set()
        self._send_queue: queue.Queue[tuple[str, int, int] | None] = queue.Queue()
        self._send_thread = threading.Thread(
            target=self._send_messages,
            name="ORGANizer MIDI output",
            daemon=True,
        )
        self._send_thread.start()
        self._manual_midi_through = self.driver.router.midi_through
        self._status = "Idle"

        for info in self._infos.values():
            if info.device_id not in self._assigned_device_ids():
                continue
            device = _make_device(info)
            self._devices[info.device_id] = device
            try:
                self.driver.register_device(
                    device, channel=self._preferred_channel(info.device_id)
                )
            except InvalidChannelAssignment:
                logger.warning("Could not restore channel for %s", info.device_id)

    @property
    def status(self) -> str:
        return self._status

    @property
    def scanning(self) -> bool:
        return self._busy_kind is not None

    @property
    def device_infos(self) -> tuple[MidiDeviceInfo, ...]:
        return tuple(self._infos.values())

    def is_connected(self, device_id: str) -> bool:
        with self._lock:
            device = self._devices.get(device_id)
            return bool(device and device.connected)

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

    def start(self) -> None:
        self.rescan()

    def rescan(self) -> None:
        if not self._begin_job("rescan"):
            return
        self._run_job("rescan", self._rescan)

    def scan_automatically(self) -> None:
        if not self._begin_job("automatic scan"):
            return
        cancel_event = threading.Event()
        self._auto_scan_cancel = cancel_event
        self._run_job("automatic scan", lambda: self._wait_for_message(cancel_event))

    def cancel_automatic_scan(self) -> None:
        if self._auto_scan_cancel is not None:
            self._auto_scan_cancel.set()
            self.status_changed.emit("Cancelling automatic MIDI scan...")

    def ensure_assigned_devices(self) -> None:
        self._run_auxiliary("register devices", self._register_assigned_devices)

    def sync_couplers(self, state: OrganState | None = None) -> None:
        current_state = state or self.organ_service.state
        self._run_auxiliary(
            "update couplers", lambda: self._apply_couplers(current_state)
        )

    def set_midi_through(self, enabled: bool) -> None:
        self._manual_midi_through = bool(enabled)
        self._run_auxiliary(
            "set MIDI through",
            lambda: self.driver.set_midi_through(
                self._manual_midi_through
                or any(
                    item.enabled
                    and item.source_id != item.destination_id
                    for item in self.organ_service.state.couplers
                )
            ),
        )

    def assign_channel(self, device_id: str, channel: int) -> None:
        self._run_auxiliary(
            "assign MIDI channel",
            lambda: self.driver.assign_channel(device_id, channel),
        )

    def suggested_channel(
        self, device_id: str, excluding_keyboard_id: str | None = None
    ) -> int:
        same_device = next(
            (
                item.channel
                for item in self.organ_service.state.keyboards
                if item.device_id == device_id
                and item.object_id != excluding_keyboard_id
            ),
            None,
        )
        if same_device is not None:
            return same_device
        reservations = self.driver.reserved_channels
        if device_id in reservations:
            return reservations[device_id]
        occupied = set(reservations.values())
        occupied.update(
            item.channel
            for item in self.organ_service.state.keyboards
            if item.object_id != excluding_keyboard_id
        )
        available = next(
            (channel for channel in range(1, 17) if channel not in occupied), None
        )
        if available is None:
            raise ValueError("All 16 logical MIDI channels are assigned")
        return available

    def validate_channel_assignment(self, device_id: str, channel: int) -> None:
        for assigned_device, assigned_channel in self.driver.reserved_channels.items():
            if assigned_device != device_id and assigned_channel == channel:
                raise ValueError(f"Logical channel {channel} is already assigned")

    def shutdown(self) -> None:
        self.cancel_automatic_scan()
        self._send_queue.put(None)
        self._pool.waitForDone(2000)
        self._send_thread.join(timeout=2)
        if self.driver.running:
            self.driver.stop()

    def send_cc(self, device_id: str, cc: int, value: int) -> None:
        self._send_queue.put((device_id, cc, value))

    def poll_messages(self) -> None:
        for device in tuple(self._devices.values()):
            for message in device.get_messages():
                self.message_received.emit(device.device_id, message)

    def import_configuration(self, path: str) -> None:
        self.organ_service.import_configuration(path)
        self._infos.update(self.organ_service.device_infos)
        self.rescan()

    def _begin_job(self, kind: str) -> bool:
        if self._busy_kind is not None:
            self.error_occurred.emit(
                f"Cannot start {kind}; {self._busy_kind} is already in progress."
            )
            return False
        self._busy_kind = kind
        self.scan_state_changed.emit(True, kind)
        self.status_changed.emit(f"{kind.capitalize()} in progress...")
        return True

    def _run_job(self, kind: str, operation: Callable[[], Any]) -> None:
        signals = _TaskSignals()
        signals.completed.connect(self._job_completed)
        task_operation = operation
        if kind == "rescan":
            task_operation = lambda: self._with_lock(operation)
        self._pool.start(_Task(kind, task_operation, signals))

    def _run_auxiliary(self, kind: str, operation: Callable[[], Any]) -> None:
        signals = _TaskSignals()
        signals.completed.connect(self._auxiliary_completed)
        self._pool.start(_Task(kind, lambda: self._with_lock(operation), signals))

    @Slot(str, object, object)
    def _job_completed(self, kind: str, result: Any, error: Any) -> None:
        self._busy_kind = None
        self._auto_scan_cancel = None
        self.scan_state_changed.emit(False, kind)
        if error is not None:
            self._set_status(f"{kind.capitalize()} failed")
            self.error_occurred.emit(str(error))
            self.devices_changed.emit()
            return
        if kind == "rescan":
            self.organ_service.set_device_infos(list(self._infos.values()))
            self.devices_changed.emit()
            online = sum(device.connected for device in self._devices.values())
            self._set_status(
                f"MIDI scan complete — {online} connected, "
                f"{len(self._devices) - online} offline"
            )
        elif kind == "automatic scan":
            if result is None:
                self._set_status("Automatic scan cancelled")
            else:
                self._infos[result.device_id] = result
                self._available_ids.add(result.device_id)
                self.organ_service.set_device_infos(list(self._infos.values()))
                self.devices_changed.emit()
                self.device_detected.emit(result)
                self._set_status(f"Detected {result.name}")

    @Slot(str, object, object)
    def _auxiliary_completed(self, kind: str, result: Any, error: Any) -> None:
        del result
        if error is not None:
            self.error_occurred.emit(f"{kind.capitalize()} failed: {error}")
            self._set_status(f"{kind.capitalize()} failed")
            return
        if kind == "register devices":
            self.devices_changed.emit()
        if kind == "update couplers":
            self.devices_changed.emit()

    def _rescan(self) -> list[MidiDeviceInfo]:
        infos = self.driver.available_devices()
        self._infos.update({item.device_id: item for item in infos})
        available_ids = {item.device_id for item in infos}
        self._available_ids = available_ids
        registered = {item.device_id: item for item in self.driver.devices}

        for device_id, device in registered.items():
            if device_id not in available_ids:
                device.disconnect()
                continue
            info = next(item for item in infos if item.device_id == device_id)
            if device.connected:
                device.disconnect()
            device.update_info(info)
            try:
                device.connect()
                self.driver.connection_errors.pop(device_id, None)
            except DeviceConnectionError as exc:
                self.driver.connection_errors[device_id] = exc
                logger.warning("%s", exc)

        if not self.driver.running:
            try:
                self.driver.start()
            except VirtualMidiPortError as exc:
                logger.exception("Could not start MIDI driver")
                self.error_occurred.emit(str(exc))
            else:
                if self.driver.virtual_midi_error:
                    logger.error(
                        "Virtual MIDI endpoints are unavailable: %s",
                        self.driver.virtual_midi_error,
                    )
                    self.error_occurred.emit(self.driver.virtual_midi_error)

        self._register_assigned_devices(infos)
        self._apply_couplers(self.organ_service.state)
        return infos

    def _register_assigned_devices(
        self, infos: list[MidiDeviceInfo] | None = None
    ) -> None:
        if infos is not None:
            self._infos.update({item.device_id: item for item in infos})
        assigned_ids = self._assigned_device_ids()
        registered_ids = {item.device_id for item in self.driver.devices}
        for device_id in assigned_ids - registered_ids:
            info = self._infos.get(device_id)
            if info is None:
                continue
            device = _make_device(info)
            self._devices[device_id] = device
            try:
                self.driver.register_device(
                    device, channel=self._preferred_channel(device_id)
                )
            except (DeviceConnectionError, InvalidChannelAssignment) as exc:
                logger.warning("Could not register MIDI device %s: %s", device_id, exc)
                self.error_occurred.emit(
                    f"Could not register MIDI device {info.name}: {exc}"
                )
                if isinstance(exc, DeviceConnectionError):
                    self.driver.connection_errors[device_id] = exc
        self._apply_couplers(self.organ_service.state)

    def _apply_couplers(self, state: OrganState) -> None:
        keyboards = {item.object_id: item for item in state.keyboards}
        desired: set[tuple[str, str, int]] = set()
        self_coupling: dict[str, tuple[bool, bool]] = {}
        for keyboard in state.keyboards:
            lower = any(
                item.enabled
                and item.source_id == keyboard.object_id
                and item.destination_id == keyboard.object_id
                and item.octave_shift == -12
                for item in state.couplers
            )
            higher = any(
                item.enabled
                and item.source_id == keyboard.object_id
                and item.destination_id == keyboard.object_id
                and item.octave_shift == 12
                for item in state.couplers
            )
            self_coupling[keyboard.device_id] = (
                self_coupling.get(keyboard.device_id, (False, False))[0] or lower,
                self_coupling.get(keyboard.device_id, (False, False))[1] or higher,
            )
        registered_ids = {item.device_id for item in self.driver.devices}
        for coupler in state.couplers:
            if not coupler.enabled:
                continue
            source = keyboards.get(coupler.source_id)
            destination = keyboards.get(coupler.destination_id)
            if source is None or destination is None:
                continue
            if source.device_id == destination.device_id:
                continue
            if source.device_id in registered_ids and destination.device_id in registered_ids:
                desired.add(
                    (source.device_id, destination.device_id, coupler.octave_shift)
                )

        routes = list(self.driver.router.routes)
        for route in routes:
            identity = (route.source_id, route.destination_id, route.octave_shift)
            if identity in self._managed_routes and identity not in desired:
                self.driver.router.remove_route(route)
        current = {
            (route.source_id, route.destination_id, route.octave_shift)
            for route in self.driver.router.routes
        }
        for source_id, destination_id, shift in desired - current:
            try:
                self.driver.router.add_route(
                    source_id, destination_id, octave_shift=shift
                )
            except RoutingError as exc:
                logger.warning("Could not add organ coupler route: %s", exc)
        self._managed_routes = desired

        for device_id in registered_ids:
            lower, higher = self_coupling.get(device_id, (False, False))
            try:
                self.driver.set_couple_down(device_id, lower)
                self.driver.set_couple_up(device_id, higher)
            except MissingDeviceError:
                logger.warning("Coupler endpoint disappeared: %s", device_id)
        self.driver.set_midi_through(bool(desired) or self._manual_midi_through)

    def _wait_for_message(
        self, cancel_event: threading.Event
    ) -> MidiDeviceInfo | None:
        infos = self.driver.available_devices()
        detected: queue.Queue[MidiDeviceInfo] = queue.Queue(maxsize=1)
        ports: list[Any] = []
        remove_listeners: list[Callable[[], None]] = []
        with self._lock:
            registered_devices = self._devices.copy()

        def record_message(endpoint: MidiDeviceInfo) -> None:
            if not detected.full():
                try:
                    detected.put_nowait(endpoint)
                except queue.Full:
                    pass

        try:
            for info in infos:
                if info.input_port is None:
                    continue
                registered_device = registered_devices.get(info.device_id)
                if (
                    registered_device is not None
                    and registered_device.connected
                    and registered_device.input_enabled
                ):
                    remove_listeners.append(
                        registered_device.add_message_listener(
                            lambda _message, endpoint=info: record_message(endpoint)
                        )
                    )
                    continue
                midi_in = self.driver._rtmidi.MidiIn()
                names = midi_in.get_ports()
                if (
                    info.input_port >= len(names)
                    or names[info.input_port] != info.input_name
                ):
                    MidiDevice._close_port(midi_in, cancel_callback=True)
                    continue
                midi_in.open_port(info.input_port)

                def on_message(
                    event: Any,
                    timestamp: float = 0.0,
                    *,
                    endpoint: MidiDeviceInfo = info,
                ) -> None:
                    del event
                    del timestamp
                    record_message(endpoint)

                midi_in.set_callback(on_message)
                ports.append(midi_in)
            while not cancel_event.is_set():
                try:
                    return detected.get(timeout=0.1)
                except queue.Empty:
                    continue
            return None
        finally:
            for remove_listener in remove_listeners:
                remove_listener()
            for midi_in in ports:
                MidiDevice._close_port(midi_in, cancel_callback=True)

    def _send_cc(self, device_id: str, cc: int, value: int) -> None:
        with self._lock:
            device = self._devices.get(device_id)
            if device is None or not device.connected:
                raise DeviceConnectionError(f"MIDI device '{device_id}' is offline")
            channel = self.driver.assignments.get(device_id)
            if channel is None:
                raise MissingDeviceError(
                    f"MIDI device '{device_id}' has no logical channel assignment"
                )
            self.driver.process_external_message([0xB0 | (channel - 1), cc, value])

    def _with_lock(self, operation: Callable[[], Any]) -> Any:
        with self._lock:
            return operation()

    def _send_messages(self) -> None:
        while True:
            request = self._send_queue.get()
            if request is None:
                return
            device_id, cc, value = request
            try:
                self._send_cc(device_id, cc, value)
            except Exception as exc:
                logger.exception("Could not send MIDI CC")
                self.error_occurred.emit(str(exc))

    def _assigned_device_ids(self) -> set[str]:
        state = self.organ_service.state
        assigned = {item.device_id for item in state.keyboards}
        assigned.update(item.device_id for item in state.swells)
        assigned.update(item.device_id for item in state.general_swells)
        if state.combinations is not None:
            assigned.add(state.combinations.device_id)
        if state.crescendo is not None:
            assigned.add(state.crescendo.device_id)
        return assigned

    def _preferred_channel(self, device_id: str) -> int | None:
        keyboard = next(
            (
                item
                for item in self.organ_service.state.keyboards
                if item.device_id == device_id
            ),
            None,
        )
        return keyboard.channel if keyboard is not None else None

    def _set_status(self, status: str) -> None:
        self._status = status
        self.status_changed.emit(status)


def _make_device(info: MidiDeviceInfo) -> MidiDevice:
    return MidiDevice(
        info.name,
        info.device_id,
        input_name=info.input_name,
        output_name=info.output_name,
        input_port=info.input_port,
        output_port=info.output_port,
        input_enabled=info.input_name is not None,
        output_enabled=info.output_name is not None,
    )
