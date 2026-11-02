import logging
import queue
import threading
import time
import uuid
from collections import defaultdict, deque
from collections.abc import Callable, Collection
from dataclasses import dataclass, field, replace
from typing import Any

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot

from midi import (
    DeviceConnectionError,
    MidiDevice,
    MidiDeviceInfo,
    MidiDriver,
    MidiEndpointDirection,
    MidiEndpointInfo,
)
from midi.constants import (
    COUPLER_LOGICAL_CHANNEL,
    COMBINATION_LOGICAL_CHANNEL,
    CONTROL_CHANGE,
    DEVICE_LOGICAL_CHANNELS,
    NOTE_OFF,
    NOTE_ON,
    RESERVED_LOGICAL_CHANNELS,
    VOICE_LOGICAL_CHANNELS,
)
from midi.exceptions import (
    InvalidChannelAssignment,
    MissingDeviceError,
)
from midi.traffic import describe_endpoint, log_rx
from organizer.models import MidiControlAssignment, OrganState
from organizer.services.organ_service import OrganService

logger = logging.getLogger(__name__)

MIRROR_ECHO_WINDOW_SECONDS = 0.15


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


@dataclass
class _SynchronousSend:
    operation: Callable[[], None]
    completed: threading.Event = field(default_factory=threading.Event)
    error: Exception | None = None


class MidiService(QObject):
    scan_state_changed = Signal(bool, str)
    devices_changed = Signal()
    device_detected = Signal(object)
    message_received = Signal(str, object)
    assignment_message_received = Signal(str, object, bool, object)
    assignment_scan_result = Signal(str, object, object)
    coupler_state_received = Signal(int, bool)
    voice_state_received = Signal(int, bool)
    scan_result = Signal(str, object, object)
    error_occurred = Signal(str)
    virtual_midi_unavailable = Signal(str)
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
        self._remove_external_listener = (
            self.driver.add_external_message_listener(self._host_message_received)
        )
        self._pool = QThreadPool.globalInstance()
        self._busy_kind: str | None = None
        self._lock = threading.RLock()
        self._endpoint_config_lock = threading.Lock()
        self._pending_voice_echoes: dict[tuple[int, int, bool], deque[float]] = (
            defaultdict(deque)
        )
        self._pending_coupler_echoes: dict[tuple[int, bool], deque[float]] = (
            defaultdict(deque)
        )
        self._auto_scan_cancel: threading.Event | None = None
        self._infos = organ_service.device_infos.copy()
        self._input_endpoints: dict[str, MidiEndpointInfo] = {}
        self._output_endpoints: dict[str, MidiEndpointInfo] = {}
        self._devices: dict[str, MidiDevice] = {}
        self._available_ids: set[str] = set()
        self._reported_output_failures: set[str] = set()
        self._managed_routes: set[tuple[str, str, int]] = set()
        self._assignment_scan_control_id: str | None = None
        # (device_id, wire channel, note) -> [(sent on/off state, expiry), ...]
        self._recent_mirrors: dict[
            tuple[str, int, int], list[tuple[bool, float]]
        ] = {}
        self._control_baseline: dict[str, bool] | None = None
        self._baseline_state: object | None = None
        self._send_queue: queue.Queue[
            tuple[str, int, int] | tuple[int, bool] | _SynchronousSend | None
        ] = queue.Queue()
        self._send_thread = threading.Thread(
            target=self._send_messages,
            name="ORGANizer MIDI output",
            daemon=True,
        )
        self._send_thread.start()
        self._manual_midi_through = self.driver.router.midi_through
        self._status = "Idle"

        self._clear_reserved_channel_reservations()
        for info in self._infos.values():
            if info.device_id not in self._assigned_device_ids():
                continue
            self.driver.save_device_endpoint_assignment(
                info.device_id,
                input_name=info.input_name,
                output_name=info.output_name,
                input_id=info.input_id,
                output_id=info.output_id,
            )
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
        with self._lock:
            return tuple(self._infos.values())

    @property
    def input_endpoints(self) -> tuple[MidiEndpointInfo, ...]:
        with self._lock:
            return tuple(self._input_endpoints.values())

    @property
    def output_endpoints(self) -> tuple[MidiEndpointInfo, ...]:
        with self._lock:
            return tuple(self._output_endpoints.values())

    def is_connected(self, device_id: str) -> bool:
        with self._lock:
            device = self._devices.get(device_id)
            return bool(device and device.connected)

    def is_input_connected(self, device_id: str) -> bool:
        with self._lock:
            device = self._devices.get(device_id)
            return bool(device and device.input_connected)

    def is_output_connected(self, device_id: str) -> bool:
        with self._lock:
            device = self._devices.get(device_id)
            return bool(device and device.output_connected)

    def is_registered(self, device_id: str) -> bool:
        with self._lock:
            return device_id in self._devices

    def endpoint_status(self, device_id: str) -> tuple[str, str]:
        with self._lock:
            info = self._infos.get(device_id)
            device = self._devices.get(device_id)
        input_status = (
            "Not configured"
            if info is None or info.input_name is None
            else "Connected"
            if device is not None and device.input_connected
            else "Disconnected"
        )
        output_status = (
            "Not configured"
            if info is None or info.output_name is None
            else "Connected"
            if device is not None and device.output_connected
            else "Disconnected"
        )
        return input_status, output_status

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

    def add_device_profile(self, name: str) -> MidiDeviceInfo:
        name = name.strip()
        if not name:
            raise ValueError("A MIDI device name is required")
        info = MidiDeviceInfo(
            device_id=f"configured:{uuid.uuid4()}",
            name=name,
            input_name=None,
            output_name=None,
            input_port=None,
            output_port=None,
        )
        with self._lock:
            self._infos[info.device_id] = info
            saved_infos = list(self._infos.values())
        self.organ_service.set_device_infos(saved_infos)
        self.devices_changed.emit()
        return info

    def configure_device_endpoints(
        self,
        device_id: str,
        input_endpoint_id: str | None,
        output_endpoint_id: str | None,
    ) -> None:
        self._run_auxiliary(
            "configure MIDI endpoints",
            lambda: self._configure_device_endpoints(
                device_id, input_endpoint_id, output_endpoint_id
            ),
            synchronize=False,
        )

    def disconnect_endpoint(self, device_id: str, direction: str) -> None:
        self._run_auxiliary(
            f"disconnect MIDI {direction}",
            lambda: self._set_endpoint_connection(device_id, direction, False),
            synchronize=False,
        )

    def reconnect_endpoint(self, device_id: str, direction: str) -> None:
        self._run_auxiliary(
            f"reconnect MIDI {direction}",
            lambda: self._set_endpoint_connection(device_id, direction, True),
            synchronize=False,
        )

    def start(self) -> None:
        self.rescan()

    def rescan(self) -> None:
        if not self._begin_job("rescan"):
            return
        self._run_job("rescan", self._rescan)

    def scan_automatically(self) -> bool:
        if not self._begin_job("automatic scan"):
            return False
        cancel_event = threading.Event()
        self._auto_scan_cancel = cancel_event
        self._run_job(
            "automatic scan",
            lambda: self._wait_for_message(cancel_event, message_kind="any"),
        )
        return True

    def scan_for_cc(self) -> bool:
        kind = "CC scan"
        if not self._begin_job(kind):
            return False
        cancel_event = threading.Event()
        self._auto_scan_cancel = cancel_event
        self._run_job(
            kind,
            lambda: self._wait_for_message(cancel_event, message_kind="cc"),
        )
        return True

    def scan_for_control_assignment(self, control_id: str) -> bool:
        kind = "control assignment scan"
        if not self._begin_job(kind):
            return False
        cancel_event = threading.Event()
        self._auto_scan_cancel = cancel_event
        self._assignment_scan_control_id = control_id
        self._run_job(
            kind,
            lambda: self._wait_for_message(cancel_event, message_kind="note"),
        )
        return True

    def cancel_automatic_scan(self) -> None:
        if self._auto_scan_cancel is not None:
            self._auto_scan_cancel.set()
            self._assignment_scan_control_id = None
            self.status_changed.emit("Cancelling automatic MIDI scan...")

    def ensure_assigned_devices(self) -> None:
        self._run_auxiliary("register devices", self._register_assigned_devices)

    def reload_profile_devices(self) -> None:
        with self._lock:
            self._infos = self.organ_service.device_infos.copy()
        self.rescan()

    def sync_couplers(self, state: OrganState | None = None) -> None:
        current_state = state or self.organ_service.state
        self._run_auxiliary(
            "update couplers", lambda: self._apply_couplers(current_state)
        )

    def sync_couplers_and_wait(self, state: OrganState | None = None) -> None:
        current_state = state or self.organ_service.state
        self._with_lock(lambda: self._apply_couplers(current_state))

    def sync_effective_state(
        self,
        previous: tuple[
            dict[int, bool],
            dict[tuple[str, str, int], bool],
        ],
    ) -> None:
        previous_voices, previous_couplers = previous
        current_voices, current_couplers = (
            self.organ_service.effective_state_snapshot()
        )
        for voice_id in previous_voices.keys() | current_voices.keys():
            old_enabled = previous_voices.get(voice_id, False)
            new_enabled = current_voices.get(voice_id, False)
            if old_enabled != new_enabled:
                self.send_voice_state_and_wait(voice_id, new_enabled)

        couplers_by_key = {
            coupler.key: coupler for coupler in self.organ_service.state.couplers
        }
        changed_couplers = []
        for key, coupler in couplers_by_key.items():
            old_enabled = previous_couplers.get(key, False)
            new_enabled = current_couplers[key]
            if old_enabled != new_enabled:
                self.send_coupler_state_and_wait(coupler.midi_note, new_enabled)
                changed_couplers.append(coupler)
        if changed_couplers:
            self.sync_couplers_and_wait()

    def set_midi_through(self, enabled: bool) -> None:
        self._manual_midi_through = bool(enabled)
        self._run_auxiliary(
            "set MIDI through",
            lambda: self.driver.set_midi_through(
                self._manual_midi_through
            ),
        )

    def assign_channel(self, device_id: str, channel: int) -> None:
        self.validate_channel_assignment(device_id, channel)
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
            reserved = reservations[device_id]
            if reserved in RESERVED_LOGICAL_CHANNELS:
                raise ValueError(
                    f"Logical channel {reserved} is reserved for another system"
                )
            return reserved
        occupied = {
            channel
            for channel in reservations.values()
            if channel in DEVICE_LOGICAL_CHANNELS
        }
        occupied.update(
            item.channel
            for item in self.organ_service.state.keyboards
            if item.object_id != excluding_keyboard_id
        )
        available = next(
            (
                channel
                for channel in DEVICE_LOGICAL_CHANNELS
                if channel not in occupied
            ),
            None,
        )
        if available is None:
            raise ValueError("All non-reserved logical MIDI channels are assigned")
        return available

    def validate_channel_assignment(self, device_id: str, channel: int) -> None:
        if (
            not isinstance(channel, int)
            or isinstance(channel, bool)
            or channel not in DEVICE_LOGICAL_CHANNELS
        ):
            raise ValueError(
                f"Logical channels {', '.join(map(str, sorted(RESERVED_LOGICAL_CHANNELS)))} "
                "are reserved"
            )
        for assigned_device, assigned_channel in self.driver.reserved_channels.items():
            if assigned_device != device_id and assigned_channel == channel:
                raise ValueError(f"Logical channel {channel} is already assigned")

    def shutdown(self) -> None:
        self.cancel_automatic_scan()
        self._remove_external_listener()
        self._send_queue.put(None)
        self._pool.waitForDone(2000)
        self._send_thread.join(timeout=2)
        if self.driver.running:
            self.driver.stop()

    def send_cc(self, device_id: str, cc: int, value: int) -> None:
        self._send_queue.put((device_id, cc, value))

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

    def poll_messages(self) -> None:
        for device in tuple(self._devices.values()):
            for message in device.get_messages():
                self._emit_assignment_message(device.device_id, message)
                self.message_received.emit(device.device_id, message)

    def mirror_input_message(self, device_id: str, message: list[int]) -> bool:
        with self._lock:
            device = self._devices.get(device_id)
        if device is None:
            self.error_occurred.emit(
                f"Cannot mirror MIDI input: device '{device_id}' is not registered."
            )
            return False
        paired = self._output_device(device_id)
        if paired is None:
            self.error_occurred.emit(
                f"Cannot mirror MIDI input to '{device.name}': its MIDI output "
                "is not connected."
            )
            return False
        device = paired
        echo_key = _echo_key(device.device_id, message)
        if echo_key is not None:
            self._record_echo(echo_key, _note_enabled(message))
        try:
            device.send_message(message)
        except Exception as exc:
            if echo_key is not None:
                self._forget_echo(echo_key)
            logger.exception("Could not mirror MIDI input to %s", device_id)
            self.error_occurred.emit(
                f"Could not mirror MIDI input to '{device.name}': {exc}"
            )
            return False
        return True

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

    def _run_auxiliary(
        self,
        kind: str,
        operation: Callable[[], Any],
        *,
        synchronize: bool = True,
    ) -> None:
        signals = _TaskSignals()
        signals.completed.connect(self._auxiliary_completed)
        task_operation = (
            lambda: self._with_lock(operation) if synchronize else operation()
        )
        self._pool.start(_Task(kind, task_operation, signals))

    @Slot(str, object, object)
    def _job_completed(self, kind: str, result: Any, error: Any) -> None:
        self._busy_kind = None
        self._auto_scan_cancel = None
        if error is not None:
            if kind == "control assignment scan":
                self._assignment_scan_control_id = None
            self._set_status(f"{kind.capitalize()} failed")
            self.error_occurred.emit(str(error))
            self.devices_changed.emit()
            self.scan_state_changed.emit(False, kind)
            return
        if kind == "rescan":
            self.organ_service.set_device_infos(list(self._infos.values()))
            self.devices_changed.emit()
            online = sum(device.connected for device in self._devices.values())
            self._set_status(
                f"MIDI scan complete — {online} connected, "
                f"{len(self._devices) - online} offline"
            )
        elif kind in {"automatic scan", "CC scan"}:
            if result is None:
                self._set_status(f"{kind.capitalize()} cancelled")
            else:
                info, message = result
                self._infos.setdefault(info.device_id, info)
                self._available_ids.add(info.device_id)
                self.organ_service.set_device_infos(list(self._infos.values()))
                self.devices_changed.emit()
                self.device_detected.emit(info)
                self.scan_result.emit(kind, info, message)
                self._set_status(f"Detected {info.name}")
        elif kind == "control assignment scan":
            control_id = self._assignment_scan_control_id
            self._assignment_scan_control_id = None
            if result is None:
                self._set_status("Control assignment scan cancelled")
            elif control_id is not None:
                info, message = result
                with self._lock:
                    self._infos.setdefault(info.device_id, info)
                    saved_infos = list(self._infos.values())
                self._available_ids.add(info.device_id)
                self.organ_service.set_device_infos(saved_infos)
                owner_id = self._owning_profile_id(info.device_id)
                with self._lock:
                    owner = self._infos.get(owner_id, info)
                self.assignment_scan_result.emit(control_id, owner, message)
                self._set_status(f"Detected MIDI note from {info.name}")
        self.scan_state_changed.emit(False, kind)

    @Slot(str, object, object)
    def _auxiliary_completed(self, kind: str, result: Any, error: Any) -> None:
        del result
        if error is not None:
            self.error_occurred.emit(f"{kind.capitalize()} failed: {error}")
            self._set_status(f"{kind.capitalize()} failed")
            if kind.startswith(("configure MIDI endpoints", "disconnect MIDI", "reconnect MIDI")):
                self.devices_changed.emit()
            return
        if kind == "register devices":
            self.devices_changed.emit()
        if kind == "update couplers":
            self.devices_changed.emit()
        if kind.startswith(("configure MIDI endpoints", "disconnect MIDI", "reconnect MIDI")):
            self.devices_changed.emit()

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
                logger.warning(
                    "MIDI device '%s' has no saved endpoint assignment; "
                    "configure its input and output manually.",
                    name,
                )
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
                logger.warning("%s", exc)

        if not self.driver.running:
            self.driver.start()
            if self.driver.virtual_midi_error:
                logger.error(
                    "Virtual MIDI endpoints are unavailable: %s",
                    self.driver.virtual_midi_error,
                )
                self.error_occurred.emit(self.driver.virtual_midi_error)
                self.virtual_midi_unavailable.emit(self.driver.virtual_midi_error)

        self._with_lock(lambda: self._register_assigned_devices(infos))
        self._apply_couplers(self.organ_service.state)
        return infos

    def _configure_device_endpoints(
        self,
        device_id: str,
        input_endpoint_id: str | None,
        output_endpoint_id: str | None,
    ) -> None:
        with self._endpoint_config_lock:
            with self._lock:
                current = self._infos.get(device_id)
                if current is None:
                    raise MissingDeviceError(
                        f"MIDI device '{device_id}' is not configured"
                    )
                input_endpoint = (
                    self._input_endpoints.get(input_endpoint_id)
                    if input_endpoint_id is not None
                    else None
                )
                output_endpoint = (
                    self._output_endpoints.get(output_endpoint_id)
                    if output_endpoint_id is not None
                    else None
                )
                if input_endpoint_id is not None and input_endpoint is None:
                    raise ValueError(
                        "The selected MIDI input endpoint is unavailable"
                    )
                if output_endpoint_id is not None and output_endpoint is None:
                    raise ValueError(
                        "The selected MIDI output endpoint is unavailable"
                    )
                updated = replace(
                    current,
                    input_name=input_endpoint.name if input_endpoint else None,
                    output_name=output_endpoint.name if output_endpoint else None,
                    input_port=(
                        input_endpoint.port_index if input_endpoint else None
                    ),
                    output_port=(
                        output_endpoint.port_index if output_endpoint else None
                    ),
                    input_id=input_endpoint.stable_id if input_endpoint else None,
                    output_id=(
                        output_endpoint.stable_id if output_endpoint else None
                    ),
                )
                self._infos[device_id] = updated
                device = self._devices.get(device_id)
                saved_infos = list(self._infos.values())

            self.organ_service.set_device_infos(saved_infos)
            self.driver.save_device_endpoint_assignment(
                device_id,
                input_name=updated.input_name,
                output_name=updated.output_name,
                input_id=updated.input_id,
                output_id=updated.output_id,
            )
            if device is not None:
                try:
                    device.update_info(updated)
                except DeviceConnectionError as exc:
                    self.driver.connection_errors[device_id] = exc
                    raise
                else:
                    if (
                        (updated.input_name is None or device.input_connected)
                        and (updated.output_name is None or device.output_connected)
                    ):
                        self.driver.connection_errors.pop(device_id, None)
                        self._reported_output_failures.discard(device_id)

    def _set_endpoint_connection(
        self, device_id: str, direction: str, connected: bool
    ) -> None:
        if direction not in {"input", "output"}:
            raise ValueError("MIDI endpoint direction must be 'input' or 'output'")
        with self._lock:
            info = self._infos.get(device_id)
            device = self._devices.get(device_id)
        if info is None or device is None:
            raise MissingDeviceError(
                f"MIDI device '{device_id}' is not registered"
            )
        endpoint_name = info.input_name if direction == "input" else info.output_name
        if connected:
            if endpoint_name is None:
                raise DeviceConnectionError(
                    f"MIDI {direction} endpoint is not configured for '{info.name}'"
                )
            if direction == "input":
                device.connect_input()
            else:
                device.connect_output()
            self.driver.connection_errors.pop(device_id, None)
            self._reported_output_failures.discard(device_id)
            return
        if direction == "input":
            device.disconnect_input()
        else:
            device.disconnect_output()

    @staticmethod
    def _resolve_endpoint(
        endpoints: dict[str, MidiEndpointInfo],
        stable_id: str | None,
        name: str | None,
    ) -> MidiEndpointInfo | None:
        if stable_id is not None:
            endpoint = endpoints.get(stable_id)
            if endpoint is not None:
                return endpoint
        if name is None:
            return None
        return next(
            (endpoint for endpoint in endpoints.values() if endpoint.name == name),
            None,
        )

    def _register_assigned_devices(
        self, infos: list[MidiDeviceInfo] | None = None
    ) -> None:
        if infos is not None:
            for item in infos:
                self._infos.setdefault(item.device_id, item)
        assigned_ids = self._assigned_device_ids()
        registered_ids = {item.device_id for item in self.driver.devices}
        for device_id in registered_ids - assigned_ids:
            self.driver.unregister_device(device_id)
            self._devices.pop(device_id, None)
        self._clear_reserved_channel_reservations()
        registered_ids = {item.device_id for item in self.driver.devices}
        for device_id in assigned_ids & registered_ids:
            channel = self._preferred_channel(device_id)
            if (
                channel is not None
                and self.driver.assignments.get(device_id) != channel
            ):
                self.driver.assign_channel(device_id, channel)
        for device_id in assigned_ids - registered_ids:
            info = self._infos.get(device_id)
            if info is None:
                continue
            effective = self._effective_info(info, assigned_ids)
            self.driver.save_device_endpoint_assignment(
                device_id,
                input_name=effective.input_name,
                output_name=effective.output_name,
                input_id=effective.input_id,
                output_id=effective.output_id,
            )
            device = _make_device(effective)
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


    def _emit_assignment_message(
        self, device_id: str, message: list[int]
    ) -> None:
        if self._assignment_scan_control_id is not None:
            return
        if len(message) < 3 or not 0x80 <= message[0] < 0xF0:
            return
        if self._is_mirror_echo(device_id, message):
            return
        command = message[0] & 0xF0
        if command not in {NOTE_ON, NOTE_OFF}:
            return
        channel = (message[0] & 0x0F) + 1
        note, velocity = message[1], message[2]
        if not 0 <= note <= 127 or not 0 <= velocity <= 127:
            return
        valid_control_ids = self.organ_service.midi_control_ids()
        matching = [
            control_id
            for control_id, assignment
            in self.organ_service.state.midi_assignments.items()
            if control_id in valid_control_ids
            and assignment.channel == channel
            and assignment.note == note
            and (
                assignment.device_ids is None
                or device_id in assignment.device_ids
                or device_id in {
                    self._owning_profile_id(item)
                    for item in assignment.device_ids
                }
            )
        ]
        if matching:
            self.assignment_message_received.emit(
                device_id,
                message.copy(),
                command == NOTE_ON and velocity > 0,
                matching,
            )

    def _record_echo(
        self, key: tuple[str, int, int], enabled: bool
    ) -> None:
        now = time.monotonic()
        self._recent_mirrors = {
            existing: live
            for existing, entries in self._recent_mirrors.items()
            if (live := [item for item in entries if item[1] > now])
        }
        self._recent_mirrors.setdefault(key, []).append(
            (enabled, now + MIRROR_ECHO_WINDOW_SECONDS)
        )

    def _forget_echo(self, key: tuple[str, int, int]) -> None:
        entries = self._recent_mirrors.get(key)
        if entries:
            entries.pop()
            if not entries:
                del self._recent_mirrors[key]

    def _is_mirror_echo(self, device_id: str, message: list[int]) -> bool:
        key = _echo_key(device_id, message)
        if key is None:
            return False
        now = time.monotonic()
        entries = [
            item for item in self._recent_mirrors.pop(key, []) if item[1] > now
        ]
        enabled = _note_enabled(message)
        for index, (mirrored, _expiry) in enumerate(entries):
            if mirrored == enabled:
                del entries[index]
                if entries:
                    self._recent_mirrors[key] = entries
                return True
        return False

    def sync_control_outputs(
        self,
        states: dict[str, bool],
        exclude_device_id: str | None = None,
        exclude_control_ids: Collection[str] | None = None,
    ) -> None:
        """Send Note On/Off for assigned controls whose state changed.

        ``exclude_device_id`` is skipped for the controls in
        ``exclude_control_ids`` (all controls when it is None), because that
        device caused those changes and already receives the mirror.
        A different state object (profile load/import) only re-baselines.
        """
        previous = self._control_baseline
        if self._baseline_state is not self.organ_service.state:
            previous = None
            self._baseline_state = self.organ_service.state
        self._control_baseline = dict(states)
        if previous is None:
            return
        for control_id, enabled in states.items():
            if control_id in previous and previous[control_id] != enabled:
                skip = (
                    exclude_device_id
                    if exclude_control_ids is None
                    or control_id in exclude_control_ids
                    else None
                )
                for device_id, assignment in self._output_targets(
                    control_id, skip
                ):
                    self._send_control_note(device_id, assignment, enabled)

    def pulse_control_output(
        self, control_id: str, exclude_device_id: str | None = None
    ) -> None:
        for device_id, assignment in self._output_targets(
            control_id, exclude_device_id
        ):
            self._send_control_note(device_id, assignment, True)
            self._send_control_note(device_id, assignment, False)

    def _output_targets(
        self, control_id: str, exclude_device_id: str | None
    ) -> list[tuple[str, MidiControlAssignment]]:
        assignment = self.organ_service.state.midi_assignments.get(control_id)
        if assignment is None or assignment.device_ids is None:
            return []
        targets: dict[str, MidiControlAssignment] = {}
        for device_id in assignment.device_ids:
            device = self._output_device(device_id)
            if device is None or exclude_device_id in {
                device_id,
                self._owning_profile_id(device_id),
                device.device_id,
            }:
                continue
            targets[device.device_id] = assignment
        return list(targets.items())

    def _output_device(self, device_id: str) -> MidiDevice | None:
        """The registered device whose output should answer ``device_id``."""
        for candidate in (device_id, self._owning_profile_id(device_id)):
            with self._lock:
                device = self._devices.get(candidate)
            if device is not None and device.output_connected:
                return device
        return None

    def _send_control_note(
        self,
        device_id: str,
        assignment: MidiControlAssignment,
        enabled: bool,
    ) -> bool:
        device = self._output_device(device_id)
        if device is None:
            return False
        status = (NOTE_ON if enabled else NOTE_OFF) | (assignment.channel - 1)
        message = [status, assignment.note, 127 if enabled else 0]
        key = _echo_key(device.device_id, message)
        self._record_echo(key, enabled)
        try:
            device.send_message(message)
        except Exception:
            self._forget_echo(key)
            logger.warning(
                "Could not send MIDI feedback to %s", device_id, exc_info=True
            )
            return False
        return True

    def _send_cc(self, device_id: str, cc: int, value: int) -> None:
        with self._lock:
            device = self._devices.get(device_id)
            channel = self.driver.assignments.get(device_id)
            if channel is None:
                raise MissingDeviceError(
                    f"MIDI device '{device_id}' has no logical channel assignment"
                )
            message = [0xB0 | (channel - 1), cc, value]
        self.driver.send_virtual_message(message)
        if device is None or not device.output_connected:
            raise DeviceConnectionError(
                f"MIDI output endpoint for '{device_id}' is offline"
            )
        self.driver.process_external_message(message)
        self._reported_output_failures.discard(device_id)

    def _host_message_received(self, message: list[int]) -> None:
        if len(message) < 3 or not 0x80 <= message[0] < 0xF0:
            return
        logical_channel = (message[0] & 0x0F) + 1
        command = message[0] & 0xF0
        if logical_channel == COUPLER_LOGICAL_CHANNEL:
            if command in {NOTE_ON, NOTE_OFF} and message[1] <= 127:
                enabled = command == NOTE_ON and message[2] > 0
                if self._consume_coupler_echo(message[1], enabled):
                    return
                self.coupler_state_received.emit(message[1], enabled)
            return
        if logical_channel in VOICE_LOGICAL_CHANNELS:
            if command in {NOTE_ON, NOTE_OFF} and message[1] <= 127:
                enabled = command == NOTE_ON and message[2] > 0
                if self._consume_voice_echo(
                    logical_channel, message[1], enabled
                ):
                    return
                voice_id = (
                    logical_channel - VOICE_LOGICAL_CHANNELS[0]
                ) * 128 + message[1]
                self.voice_state_received.emit(voice_id, enabled)
            return
        if logical_channel == COMBINATION_LOGICAL_CHANNEL:
            if command != CONTROL_CHANGE:
                return
            controller_device_ids = self._cc_controller_device_ids()
            device_id = next(
                (
                    device_id
                    for device_id, channel in self.driver.assignments.items()
                    if channel == logical_channel
                    and device_id in controller_device_ids
                ),
                None,
            )
            if device_id is None:
                return
            self.message_received.emit(device_id, message.copy())
            return
        device_id = next(
            (
                device_id
                for device_id, channel in self.driver.assignments.items()
                if channel == logical_channel
            ),
            None,
        )
        if device_id is not None:
            self._emit_assignment_message(device_id, message)
            self.message_received.emit(device_id, message.copy())

    def _with_lock(self, operation: Callable[[], Any]) -> Any:
        with self._lock:
            return operation()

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
                    self.error_occurred.emit(str(exc))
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

    def _assigned_device_ids(self) -> set[str]:
        state = self.organ_service.state
        assigned = {item.device_id for item in state.keyboards}
        assigned.update(item.device_id for item in state.swells)
        assigned.update(item.device_id for item in state.general_swells)
        if state.combinations is not None:
            assigned.add(state.combinations.device_id)
        if state.crescendo is not None:
            assigned.add(state.crescendo.device_id)
        claimed = set(assigned)
        for assignment in state.midi_assignments.values():
            if assignment.device_ids is None:
                candidates = [
                    info.device_id
                    for info in tuple(self._infos.values())
                    if info.input_name is not None
                ]
            else:
                candidates = assignment.device_ids
            for device_id in candidates:
                # An input another consumer already opens stays as it is, so
                # the same port is never opened by two devices.
                assigned.add(
                    device_id
                    if device_id in claimed
                    else self._owning_profile_id(device_id)
                )
        return assigned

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
            info = self._infos.get(device_id)
            if info is None or info.output_name is not None:
                return device_id
            owners = sorted(
                candidate.device_id
                for candidate in self._infos.values()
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

    def _clear_reserved_channel_reservations(self) -> None:
        combination = self.organ_service.state.combinations
        combination_device_id = (
            combination.device_id if combination is not None else None
        )
        controller_device_ids = self._cc_controller_device_ids()
        for device_id, channel in self.driver.reserved_channels.items():
            if channel not in RESERVED_LOGICAL_CHANNELS:
                continue
            if (
                channel == COMBINATION_LOGICAL_CHANNEL
                and (
                    device_id == combination_device_id
                    or device_id in controller_device_ids
                )
            ):
                continue
            self.driver.clear_channel_reservation(device_id)

    def _cc_controller_device_ids(self) -> set[str]:
        state = self.organ_service.state
        devices = {item.device_id for item in state.swells}
        devices.update(item.device_id for item in state.general_swells)
        if state.crescendo is not None:
            devices.add(state.crescendo.device_id)
        return devices

    def _preferred_channel(self, device_id: str) -> int | None:
        keyboard = next(
            (
                item
                for item in self.organ_service.state.keyboards
                if item.device_id == device_id
            ),
            None,
        )
        combination = self.organ_service.state.combinations
        if (
            combination is not None
            and combination.device_id == device_id
        ):
            if keyboard is not None:
                raise InvalidChannelAssignment(
                    "A Combinations device cannot share a MIDI endpoint with "
                    "a keyboard"
                )
            return COMBINATION_LOGICAL_CHANNEL
        if keyboard is not None:
            if keyboard.channel not in DEVICE_LOGICAL_CHANNELS:
                raise InvalidChannelAssignment(
                    f"Keyboard '{keyboard.name}' uses reserved logical channel "
                    f"{keyboard.channel}"
                )
            return keyboard.channel

        saved_channel = self.driver.reserved_channels.get(device_id)
        if saved_channel in DEVICE_LOGICAL_CHANNELS:
            return saved_channel
        if (
            saved_channel == COMBINATION_LOGICAL_CHANNEL
            and device_id in self._cc_controller_device_ids()
        ):
            return saved_channel
        if saved_channel in RESERVED_LOGICAL_CHANNELS:
            logger.warning(
                "Ignoring saved MIDI channel %s for %s because it is reserved",
                saved_channel,
                device_id,
            )
        occupied = {
            channel
            for other_id, channel in self.driver.reserved_channels.items()
            if other_id != device_id and channel in DEVICE_LOGICAL_CHANNELS
        }
        occupied.update(
            channel
            for other_id, channel in self.driver.assignments.items()
            if other_id != device_id and channel in DEVICE_LOGICAL_CHANNELS
        )
        available = next(
            (
                channel
                for channel in DEVICE_LOGICAL_CHANNELS
                if channel not in occupied
            ),
            None,
        )
        if available is None:
            raise InvalidChannelAssignment(
                "All non-reserved logical MIDI channels are assigned"
            )
        return available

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
        input_id=info.input_id,
        output_id=info.output_id,
        input_enabled=info.input_name is not None,
        output_enabled=info.output_name is not None,
    )


def _matches_scan(message: list[int], message_kind: str) -> bool:
    if message_kind == "any":
        return bool(message)
    if len(message) < 3:
        return False
    status = message[0] & 0xF0
    if message_kind == "cc":
        return status == 0xB0
    if message_kind == "note":
        return (
            status in {NOTE_ON, NOTE_OFF}
            and 0 <= message[0] & 0x0F <= 15
            and 0 <= message[1] <= 127
            and 0 <= message[2] <= 127
        )
    return False


def _echo_key(
    device_id: str, message: list[int]
) -> tuple[str, int, int] | None:
    if len(message) < 3 or message[0] & 0xF0 not in {NOTE_ON, NOTE_OFF}:
        return None
    return (device_id, message[0] & 0x0F, message[1])


def _note_enabled(message: list[int]) -> bool:
    return message[0] & 0xF0 == NOTE_ON and message[2] > 0
