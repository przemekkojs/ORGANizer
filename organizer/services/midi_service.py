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
from organizer.services.midi_components.channels import ChannelPlanner
from organizer.services.midi_components.context import MidiContext
from organizer.services.midi_components.organ_output import OrganOutput
from organizer.services.midi_components.helpers import (
    echo_key as _echo_key,
    make_device as _make_device,
    matches_scan as _matches_scan,
    note_enabled as _note_enabled,
)
from organizer.services.midi_components.jobs import (
    Task as _Task,
    TaskSignals as _TaskSignals,
)
from organizer.services.organ_service import OrganService

logger = logging.getLogger(__name__)

MIRROR_ECHO_WINDOW_SECONDS = 0.15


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
        self._ctx = MidiContext(
            organ_service=organ_service,
            driver=self.driver,
            lock=threading.RLock(),
            endpoint_config_lock=threading.Lock(),
            manual_midi_through=self.driver.router.midi_through,
        )
        self._channels = ChannelPlanner(self._ctx)
        self._auto_scan_cancel: threading.Event | None = None
        self._infos = organ_service.device_infos.copy()
        self._assignment_scan_control_id: str | None = None
        # (device_id, wire channel, note) -> [(sent on/off state, expiry), ...]
        self._recent_mirrors: dict[
            tuple[str, int, int], list[tuple[bool, float]]
        ] = {}
        self._control_baseline: dict[str, bool] | None = None
        self._baseline_state: object | None = None
        self._output = OrganOutput(
            self._ctx,
            send_cc=lambda device_id, cc, value: self._send_cc(
                device_id, cc, value
            ),
            report_error=lambda message: self.error_occurred.emit(message),
        )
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

    # Shared state lives in the MidiContext; these keep the legacy names.
    @property
    def _lock(self) -> threading.RLock:
        return self._ctx.lock

    @property
    def _endpoint_config_lock(self) -> threading.Lock:
        return self._ctx.endpoint_config_lock

    @property
    def _infos(self) -> dict[str, MidiDeviceInfo]:
        return self._ctx.infos

    @_infos.setter
    def _infos(self, value: dict[str, MidiDeviceInfo]) -> None:
        self._ctx.infos = value

    @property
    def _input_endpoints(self) -> dict[str, MidiEndpointInfo]:
        return self._ctx.input_endpoints

    @_input_endpoints.setter
    def _input_endpoints(self, value: dict[str, MidiEndpointInfo]) -> None:
        self._ctx.input_endpoints = value

    @property
    def _output_endpoints(self) -> dict[str, MidiEndpointInfo]:
        return self._ctx.output_endpoints

    @_output_endpoints.setter
    def _output_endpoints(self, value: dict[str, MidiEndpointInfo]) -> None:
        self._ctx.output_endpoints = value

    @property
    def _devices(self) -> dict[str, MidiDevice]:
        return self._ctx.devices

    @property
    def _available_ids(self) -> set[str]:
        return self._ctx.available_ids

    @_available_ids.setter
    def _available_ids(self, value: set[str]) -> None:
        self._ctx.available_ids = value

    @property
    def _reported_output_failures(self) -> set[str]:
        return self._ctx.reported_output_failures

    @property
    def _managed_routes(self) -> set[tuple[str, str, int]]:
        return self._ctx.managed_routes

    @property
    def _manual_midi_through(self) -> bool:
        return self._ctx.manual_midi_through

    @_manual_midi_through.setter
    def _manual_midi_through(self, value: bool) -> None:
        self._ctx.manual_midi_through = value

    def _cc_controller_device_ids(self) -> set[str]:
        return self._channels._cc_controller_device_ids()

    def _preferred_channel(self, device_id: str) -> int | None:
        return self._channels._preferred_channel(device_id)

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
        return self._channels.suggested_channel(device_id, excluding_keyboard_id)

    def validate_channel_assignment(self, device_id: str, channel: int) -> None:
        self._channels.validate_channel_assignment(device_id, channel)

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
        self._output.send_voice_state(voice_id, enabled)

    def send_voice_state_and_wait(self, voice_id: int, enabled: bool) -> None:
        self._output.send_voice_state_and_wait(voice_id, enabled)

    def send_coupler_state_and_wait(self, note: int, enabled: bool) -> None:
        self._output.send_coupler_state_and_wait(note, enabled)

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

    @property
    def _send_queue(self):
        return self._output._send_queue

    @property
    def _send_thread(self) -> threading.Thread:
        return self._output._send_thread

    def _apply_couplers(self, state: OrganState) -> None:
        self._output._apply_couplers(state)

    def _wait_for_message(
        self, cancel_event: threading.Event, *, message_kind: str
    ) -> tuple[MidiDeviceInfo, list[int]] | None:
        return self._output._wait_for_message(
            cancel_event, message_kind=message_kind
        )

    def _send_voice_state(self, voice_id: int, enabled: bool) -> None:
        self._output._send_voice_state(voice_id, enabled)

    def _consume_coupler_echo(self, note: int, enabled: bool) -> bool:
        return self._output._consume_coupler_echo(note, enabled)

    def _consume_voice_echo(
        self, channel: int, note: int, enabled: bool
    ) -> bool:
        return self._output._consume_voice_echo(channel, note, enabled)

    def _set_status(self, status: str) -> None:
        self._status = status
        self.status_changed.emit(status)
