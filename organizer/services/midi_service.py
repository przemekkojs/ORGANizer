import logging
import threading
import uuid
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QThreadPool, QTimer, Signal, Slot

from midi import (
    MidiDevice,
    MidiCommunicationDriver,
    MidiDeviceInfo,
    MidiEndpointInfo,
)
from midi.constants import (
    COUPLER_LOGICAL_CHANNEL,
    COMBINATION_LOGICAL_CHANNEL,
    CONTROL_CHANGE,
    VOICE_LOGICAL_CHANNELS,
)
from midi.exceptions import InvalidChannelAssignment
from organizer.models import (
    OrganState,
    is_button_control,
    is_assigned,
    midi_control_id,
)
from organizer.services.accompaniment import Accompaniment
from organizer.services.midi_components.assignments import (
    HOST,
    AssignmentFeedback,
)
from organizer.services.midi_components.channels import ChannelPlanner
from organizer.services.midi_components.context import MidiContext
from organizer.services.midi_components.endpoints import EndpointManager
from organizer.services.midi_components.engine_adapter import (
    EngineAdapter,
    voice_key,
)
from organizer.services.midi_components.scanner import (
    DeviceScanner,
    owning_profile_id,
)
from organizer.services.midi_components.switch_output import SwitchOutputSync
from organizer.services.midi_components.organ_output import OrganOutput
from organizer.services.midi_components.helpers import (
    detected_name,
    make_device as _make_device,
)
from organizer.services.midi_components.jobs import (
    Task as _Task,
    TaskSignals as _TaskSignals,
)
from organizer.services.organ_components.cancelers import GENERAL_SCOPE
from organizer.services.organ_service import OrganService

logger = logging.getLogger(__name__)

_ENDPOINT_JOBS = ("configure MIDI endpoints", "disconnect MIDI", "reconnect MIDI")


class MidiService(QObject):
    scan_state_changed = Signal(bool, str)
    devices_changed = Signal()
    device_detected = Signal(object)
    message_received = Signal(str, object)
    assignment_message_received = Signal(str, object, bool, object)
    assignment_scan_result = Signal(str, object, object)
    scan_result = Signal(str, object, object)
    error_occurred = Signal(str)
    virtual_midi_unavailable = Signal(str)
    status_changed = Signal(str)
    # (control_id, value): the engine applied, timed out or received an
    # external change; the model is already updated when this is emitted.
    control_state_changed = Signal(str, int, bool)  # (id, value, external)
    # Keyboard input stopped, restarted or was (dis)connected, so Note Offs
    # of held keys may never arrive (rescan start/end, endpoint
    # (re)connect/configure, shutdown). The sound engine releases all notes.
    note_inputs_reset = Signal()

    def __init__(
        self, organ_service: OrganService, *, rtmidi_module: Any = None
    ) -> None:
        super().__init__()
        self.organ_service = organ_service
        self.driver = MidiCommunicationDriver(
            config_path=organ_service.config_path.parent / "midi-backend.json"
            if organ_service.config_path is not None
            else None,
            rtmidi_module=rtmidi_module,
        )
        self._remove_external_listener = (
            self.driver.add_external_message_listener(self._host_message_received)
        )
        self._pool = QThreadPool.globalInstance()
        self._shut_down = False
        self._startup_couplers_sent = False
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
        # Program changes heard by the running assignment scan.
        self._scan_programs: list[tuple[MidiDeviceInfo, int, int]] = []
        self._feedback = AssignmentFeedback(
            self._ctx,
            assignment_scan_control_id=lambda: self._assignment_scan_control_id,
            owning_profile_id=lambda device_id: self._owning_profile_id(
                device_id
            ),
            assignment_message_received=lambda *args: (
                self.assignment_message_received.emit(*args)
            ),
            report_error=lambda message: self.error_occurred.emit(message),
            engine_confirmers=lambda control_id: (
                self._engine_adapter.confirmers_of(control_id)
                if self._engine_adapter is not None
                else None
            ),
        )
        # Lamps and tabs of the other message types.
        self._switch_output = SwitchOutputSync(
            organ_service,
            self._send_switch,
            self._feedback.expect_echo,
            forget_echo=self._feedback.forget_echo,
            # Lock-free, unlike ``_owning_profile_id``: used on every poll.
            owner=lambda device_id: owning_profile_id(
                self._infos.copy(), device_id),
            clock=lambda: self._feedback._clock(),
        )
        self._feedback.switch_pressed = self._switch_output.pressed
        self.accompaniment = Accompaniment(organ_service, self)
        self._output = OrganOutput(
            self._ctx,
            send_cc=lambda device_id, cc, value: self._send_cc(
                device_id, cc, value
            ),
            report_error=lambda message: self.error_occurred.emit(message),
        )
        self._endpoints = EndpointManager(
            self._ctx,
            preferred_channel=lambda device_id: self._preferred_channel(
                device_id
            ),
            cc_controller_device_ids=lambda: self._cc_controller_device_ids(),
            effective_info=lambda info, assigned: self._effective_info(
                info, assigned
            ),
            owning_profile_id=lambda device_id: self._owning_profile_id(
                device_id
            ),
            apply_couplers=lambda state: self._apply_couplers(state),
            report_error=lambda message: self.error_occurred.emit(message),
        )
        self._scanner = DeviceScanner(
            self._ctx,
            assigned_device_ids=lambda: self._assigned_device_ids(),
            register_assigned_devices=lambda infos=None: (
                self._register_assigned_devices(infos)
            ),
            apply_couplers=lambda state: self._apply_couplers(state),
            report_error=lambda message: self.error_occurred.emit(message),
            report_virtual_midi_unavailable=lambda message: (
                self.virtual_midi_unavailable.emit(message)
            ),
        )
        self._status = "Idle"
        self._engine_adapter: EngineAdapter | None = None
        # Whether the built-in sound engine plays (``set_local_sound``); then
        # a missing host port no longer blocks registers.
        self._local_sound: Callable[[], bool] = lambda: False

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
                # LOG: logger.warning("Could not restore channel for %s", info.device_id)
                pass  # LOG: placeholder
        # The app's own engine confirms every organ change (request/apply).
        self.attach_engine(self.driver)
        # Messages of the other switch types are not keyboard notes.
        self._feedback.refresh_filter()
        self.driver.set_message_filter(self._feedback.consumes)
        # Tremolos are model-only: after a change, feed their assignment back.
        self._remove_tremolo_listener = organ_service.add_tremolo_listener(
            self._feedback.send_state_feedback
        )
        # So are the Floating Division and accessory switches.
        self._remove_aux_listener = organ_service.add_aux_listener(
            lambda key: self._feedback.send_state_feedback(
                midi_control_id("aux", key))
        )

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
        return self._endpoints.is_connected(device_id)

    def is_input_connected(self, device_id: str) -> bool:
        return self._endpoints.is_input_connected(device_id)

    def is_output_connected(self, device_id: str) -> bool:
        return self._endpoints.is_output_connected(device_id)

    def host_available(self) -> bool:
        """The virtual host (Hauptwerk) ports are in use and opened without
        error."""
        return self.driver.host_enabled and not self.driver.virtual_midi_error

    def set_host_enabled(self, enabled: bool) -> None:
        """Use an external organ program or not (Preferences). Off: its ports
        stay closed and every change applies model-only."""
        if not self.driver.set_host_enabled(enabled):
            return
        if enabled and self.driver.running:
            if self.driver.virtual_midi_error:
                self.error_occurred.emit(self.driver.virtual_midi_error)
                self.virtual_midi_unavailable.emit(self.driver.virtual_midi_error)
            else:
                self._startup_couplers_sent = False
                self._send_startup_couplers()  # the program learns the state
        self.devices_changed.emit()

    def missing_host_ports(self) -> tuple[str, ...]:
        """Names of the loopMIDI host ports that did not open."""
        return tuple(
            name
            for name, available in (
                (self.driver.input_port_name, self.driver.virtual_input_available),
                (self.driver.output_port_name, self.driver.virtual_output_available),
            )
            if not available
        )

    def set_local_sound(self, predicate: Callable[[], bool]) -> None:
        """Tell whether the built-in sound engine plays (called on engine
        threads too, so it must only read attributes). With it on and the
        host ports down, registers work model-only without the host."""
        self._local_sound = predicate

    def registers_available(self) -> bool:
        """Registers can sound: through the host, or the built-in engine."""
        return self.host_available() or bool(self._local_sound())

    def is_registered(self, device_id: str) -> bool:
        return self._endpoints.is_registered(device_id)

    def endpoint_status(self, device_id: str) -> tuple[str, str]:
        return self._endpoints.endpoint_status(device_id)

    def is_available(self, device_id: str) -> bool:
        return self._endpoints.is_available(device_id)

    def device_status(self, device_id: str) -> str:
        return self._endpoints.device_status(device_id)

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
        # MainWindow queues start() with QTimer.singleShot(0); a window
        # closed before that fires must not start a new engine.
        if self._shut_down:
            return
        self.rescan()

    def rescan(self) -> None:
        if not self._begin_job("rescan"):
            return
        self._reset_note_inputs()  # devices are disconnected and reopened
        self._feedback.reset_decoders()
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

    def start_cc_calibration(self) -> bool:
        """Collect the values pedals send until ``cancel_automatic_scan``."""
        kind = "CC calibration"
        if not self._begin_job(kind):
            return False
        self._scanner._cc_seen = {}
        self.apply_cc_ranges()  # none while scanning: the raw values are wanted
        cancel_event = threading.Event()
        self._auto_scan_cancel = cancel_event
        self._run_job(
            kind,
            lambda: self._wait_for_message(cancel_event, message_kind="cc range"),
        )
        return True

    def cc_calibration(self) -> tuple[str, int, int, int] | None:
        """``(device_id, cc, lowest, highest)`` of the widest CC heard."""
        seen = self._scanner._cc_seen.copy()
        if not seen:
            return None
        (device_id, cc), (low, high) = max(
            seen.items(), key=lambda item: item[1][1] - item[1][0])
        return self._owning_profile_id(device_id), cc, low, high

    def apply_cc_ranges(self) -> None:
        """Give each device the ranges of its pedals."""
        ranges: dict[str, dict[int, tuple[int, int]]] = {}
        if not self.scanning:
            state = self.organ_service.state
            for item in (state.crescendo, *state.swells, *state.general_swells):
                if item is not None and (item.cc_min, item.cc_max) != (0, 127):
                    ranges.setdefault(item.device_id, {})[item.cc] = (
                        item.cc_min, item.cc_max)
        for device in tuple(self._devices.values()):
            device.cc_ranges = ranges.get(device.device_id, {})

    def scan_for_note(self) -> bool:
        """The next key press; reported by ``scan_result`` as "note scan"."""
        kind = "note scan"
        if not self._begin_job(kind):
            return False
        cancel_event = threading.Event()
        self._auto_scan_cancel = cancel_event
        self._run_job(
            kind,
            lambda: self._wait_for_message(cancel_event, message_kind="note on"),
        )
        return True

    def scan_for_control_assignment(self, control_id: str) -> bool:
        kind = "control assignment scan"
        if not self._begin_job(kind):
            return False
        cancel_event = threading.Event()
        self._auto_scan_cancel = cancel_event
        self._assignment_scan_control_id = control_id
        programs: list[tuple[MidiDeviceInfo, int, int]] = []
        self._scan_programs = programs
        self._run_job(
            kind,
            lambda: self._wait_for_message(
                cancel_event, message_kind="switch", programs=programs
            ),
        )
        return True

    def cancel_automatic_scan(self) -> None:
        if self._auto_scan_cancel is not None:
            self._auto_scan_cancel.set()
            self._drop_scanned_messages()
            self._assignment_scan_control_id = None
            self.status_changed.emit("Cancelling automatic MIDI scan...")

    def _drop_scanned_messages(self) -> None:
        """Read what devices sent while scanning before dispatch resumes, so a
        scanned press does not also operate its current control."""
        if self._assignment_scan_control_id is not None and not self._shut_down:
            self.poll_messages()

    def set_combination_set_state(self, predicate: Callable[[], bool]) -> None:
        """Tell whether the Combinations Set mode is on (UI thread)."""
        self._feedback.combination_set_state = predicate

    def ensure_assigned_devices(self) -> None:
        self._feedback.refresh_filter()
        self._run_auxiliary("register devices", self._register_assigned_devices)

    def reload_profile_devices(self) -> None:
        with self._lock:
            self._infos = self.organ_service.device_infos.copy()
        self._switch_output.reset_positions()
        self.rescan()

    def sync_couplers(self, state: OrganState | None = None) -> None:
        current_state = state or self.organ_service.state
        self._run_auxiliary(
            "update couplers", lambda: self._apply_couplers(current_state)
        )

    def sync_couplers_and_wait(self, state: OrganState | None = None) -> None:
        current_state = state or self.organ_service.state
        self._with_lock(lambda: self._apply_couplers(current_state))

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

    def channel_holders(
        self, device_id: str, channel: int, keyboard_id: str | None = None
    ) -> list[tuple[str, tuple[str, ...]]]:
        return self._channels.channel_holders(device_id, channel, keyboard_id)

    def abandoned_device(self, keyboard_id: str, device_id: str) -> str | None:
        return self._channels.abandoned_device(keyboard_id, device_id)

    def release_channel(self, device_id: str) -> None:
        """Forget the device's logical channel; a later registration picks anew."""
        with self._lock:
            if any(item.device_id == device_id for item in self.driver.devices):
                self.driver.unregister_device(device_id)
                self._devices.pop(device_id, None)
            self.driver.clear_channel_reservation(device_id)

    def validate_channel_assignment(self, device_id: str, channel: int) -> None:
        self._channels.validate_channel_assignment(device_id, channel)

    def shutdown(self) -> None:
        self._shut_down = True
        self._reset_note_inputs()
        self.cancel_automatic_scan()
        self._remove_external_listener()
        self._remove_tremolo_listener()
        self._remove_aux_listener()
        self.driver.set_message_filter(None)
        if self._engine_adapter is not None:
            self.organ_service.set_change_requester(None)
        self._send_queue.put(None)
        self._pool.waitForDone(2000)
        self._send_thread.join(timeout=2)
        if self.driver.running:
            self.driver.stop()

    def attach_engine(self, engine: Any) -> EngineAdapter:
        """Route organ mutations through a confirming engine (request/apply)."""
        adapter = EngineAdapter(
            engine,
            self.organ_service,
            channel_for_device=lambda device_id: self.driver.assignments.get(
                device_id
            ),
            owning_profile_id=self._owning_profile_id,
            device_has_output=self._device_has_output,
            routes_signature=lambda: tuple(sorted(self.driver.assignments.items())),
            host_available=self.host_available,
            host_optional=lambda: (
                not self.driver.host_enabled or self._local_sound()),
            parent=self,
        )
        adapter.midi_error.connect(self.error_occurred.emit)
        for signal, external in (
            (adapter.change_applied, False),
            (adapter.change_timed_out, False),
            (adapter.external_change, True),
        ):
            signal.connect(
                lambda cid, value, external=external: self._engine_changed(
                    cid, value, external
                )
            )
        previous = self._engine_adapter
        self._engine_adapter = adapter
        # Collisions found while building the adapter were emitted before
        # anyone listened; replay them once the event loop runs (after the
        # UI has connected error_occurred).
        QTimer.singleShot(0, adapter.replay_collisions)
        if previous is not None:
            previous.deleteLater()
        return adapter

    def _send_startup_couplers(self) -> None:
        """After the first scan, send the coupler states (default unisons on)
        to the host and to devices with a MIDI OUT, unconfirmed. Once per
        run; a no-op without an engine."""
        if self._startup_couplers_sent or self._engine_adapter is None:
            return
        self._startup_couplers_sent = True
        for coupler in self.organ_service.state.couplers:
            self._engine_adapter.send_state(
                midi_control_id("coupler", *coupler.key),
                int(coupler.sounds),
            )
        # Fonds/Anches switches (default ON, runtime only) reach only devices
        # assigned to them; an unassigned switch has no route and is skipped.
        for kind in ("anches", "fonds", "couplers", "octaves"):
            for scope in (
                GENERAL_SCOPE,
                *(keyboard.object_id for keyboard in self.organ_service.state.keyboards),
            ):
                self._engine_adapter.send_state(
                    midi_control_id("canceler", kind, scope),
                    int(self.organ_service.group_state(kind, scope)),
                )
        # Tremolos have no protocol key: only assigned ones are sent, as
        # unconfirmed assignment feedback (host and assigned devices).
        for keyboard_id, tremolo in self.organ_service.state.tremolos.items():
            control_id = midi_control_id("tremolo", keyboard_id)
            if control_id in self.organ_service.state.midi_assignments:
                tremolo.announced = tremolo.is_enabled
                self._feedback.send_state_feedback(control_id)
        for key, register in self.organ_service.state.aux.items():
            control_id = midi_control_id("aux", key)
            if control_id in self.organ_service.state.midi_assignments:
                register.announced = register.is_enabled
                self._feedback.send_state_feedback(control_id)

    @property
    def transpose(self) -> int:
        return self.driver.transpose

    def set_transpose(self, semitones: int) -> None:
        self.driver.set_transpose(semitones)

    def _release_sostenuto(self) -> None:
        """Sostenuto goes off with the held notes, in the driver and on lamps."""
        state = self.organ_service.state
        held = [k.object_id for k in state.keyboards if k.sostenuto_on]
        self.organ_service.release_sostenuto()
        self.driver.set_sostenuto(())
        for keyboard_id in held:
            control_id = midi_control_id("sostenuto", keyboard_id)
            self.control_state_changed.emit(control_id, 0, False)

    def _reset_note_inputs(self) -> None:
        self.accompaniment.reset()
        self._release_sostenuto()
        self.note_inputs_reset.emit()

    def panic_registers(self) -> None:
        """Panic: Off to the host and devices at once (no confirmation), then
        every register OFF in the model, then device lamps follow."""
        adapter = self._engine_adapter
        if adapter is not None:
            try:
                adapter.panic_registers_off()
            except Exception:
                logger.exception("Panic (registers) could not reach the engine")
        self.accompaniment.reset()
        self._release_sostenuto()  # before the model forgets who held
        self.organ_service.panic_reset_registers()
        state = self.organ_service.state
        for control_id in tuple(state.midi_assignments):
            if control_id.partition(":")[0] in {"voice", "coupler", "tremolo", "aux"}:
                self._feedback.send_state_feedback(control_id)
        self._switch_output.sync()

    def panic_keyboards(self) -> None:
        """Panic: Note Off on every keyboard channel and note, immediately;
        the sound engine releases its pipes through ``note_inputs_reset``."""
        adapter = self._engine_adapter
        if adapter is not None:
            try:
                adapter.panic_keyboards_off()
            except Exception:
                logger.exception("Panic (keyboards) could not reach the engine")
        self._reset_note_inputs()

    def _device_has_output(self, device_id: str) -> bool:
        """A device profile with a MIDI OUT configured confirms changes."""
        with self._lock:
            info = self._infos.get(device_id)
        return info is not None and info.output_name is not None

    def _engine_changed(self, control_id: str, value: int, external: bool) -> None:
        self._feedback.send_state_feedback(control_id)
        self.control_state_changed.emit(control_id, value, external)

    def request_control_state(self, control_id: str, enabled: bool) -> bool:
        """Request an assigned control's on/off state through the engine
        (feedback for UI-only controls such as the Combinations Set mode)."""
        self._switch_output.set_state(control_id, enabled)
        if self._engine_adapter is None:
            return False
        return self._engine_adapter.request(
            control_id, int(bool(enabled)), int(not enabled)
        )

    @property
    def engine_adapter(self) -> EngineAdapter | None:
        return self._engine_adapter

    def refresh_engine_routes(self) -> None:
        """Rebuild the engine's control routes after structural changes."""
        self._feedback.refresh_filter()
        if self._engine_adapter is not None:
            self._engine_adapter.invalidate()

    def send_cc(self, device_id: str, cc: int, value: int) -> None:
        if not is_assigned(device_id):
            return  # a swell created from samples has no device yet
        self._send_queue.put((device_id, cc, value))

    def release_voice(self, voice_id: int) -> None:
        """Voice leaving the model (removed, profile switch): tell the host
        Off through the engine, unconfirmed (nothing is left to confirm)."""
        if not 0 <= voice_id <= 255:
            raise ValueError("Voice ID must be between 0 and 255")
        adapter = self._engine_adapter
        engine = getattr(adapter, "_engine", None)
        if engine is None or adapter._host_skipped():
            return  # the host ports are down: nothing to tell
        engine.send_unconfirmed(voice_key(voice_id), 0, {"host"})

    def set_input_capture(self, active: bool) -> None:
        """While on, what devices send is heard by scans only: it plays
        nothing, operates nothing and reaches no host."""
        if not active:
            self.poll_messages()  # drop what was queued meanwhile
        self.driver.input_capture = bool(active)

    def poll_messages(self) -> None:
        self._feedback.refresh_filter()  # catches pruned or replaced assignments
        self.apply_cc_ranges()
        for device in tuple(self._devices.values()):
            for message in device.get_messages():
                if self.driver.input_capture:
                    continue
                self._emit_assignment_message(device.device_id, message)
                self.message_received.emit(device.device_id, message)
        self._switch_output.sync()

    def _send_switch(self, device_id: str, message: list[int]) -> bool:
        # Without the context lock: a rescan holds it for its whole run.
        device = self._devices.get(device_id)
        if device is None or not device.output_connected:
            return False
        try:
            device.send_message(message)
        except Exception:
            return False
        return True

    def import_configuration(self, path: str) -> None:
        self.organ_service.import_configuration(path)
        self._infos.update(self.organ_service.device_infos)
        self._switch_output.reset_positions()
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
        self._feedback.refresh_filter()  # device owners may have changed
        if kind == "rescan":
            # Notes pressed while the rescan reopened the inputs.
            self._reset_note_inputs()
        if kind == "control assignment scan":
            self._drop_scanned_messages()
            for info, channel, program in self._scan_programs:
                # A cancelled scan has not recorded the endpoint.
                infos = self._infos.copy()
                infos.setdefault(info.device_id, info)
                self._switch_output.detected(
                    owning_profile_id(infos, info.device_id), channel, program)
            self._scan_programs = []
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
            self._send_startup_couplers()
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
        elif kind == "note scan":
            if result is None:
                self._set_status("Note scan cancelled")
            else:
                info, message = result
                self._infos.setdefault(info.device_id, info)
                self._available_ids.add(info.device_id)
                self.organ_service.set_device_infos(list(self._infos.values()))
                self.devices_changed.emit()
                self._set_status(f"Detected a key on {info.name}")
                self.scan_result.emit(kind, info, message)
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
                self._set_status(
                    f"Detected MIDI {detected_name(message)} from {info.name}"
                )
        self.scan_state_changed.emit(False, kind)

    @Slot(str, object, object)
    def _auxiliary_completed(self, kind: str, result: Any, error: Any) -> None:
        del result
        self._feedback.refresh_filter()
        if kind.startswith(_ENDPOINT_JOBS):
            self._reset_note_inputs()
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

    def _host_message_received(self, message: list[int]) -> None:
        if len(message) < 3 or not 0x80 <= message[0] < 0xF0:
            return
        if self._feedback.host_message(message):
            return  # the echo of our own tremolo feedback
        logical_channel = (message[0] & 0x0F) + 1
        command = message[0] & 0xF0
        if (
            logical_channel == COUPLER_LOGICAL_CHANNEL
            or logical_channel in VOICE_LOGICAL_CHANNELS
        ):
            # Voice and coupler messages from the host are confirmations or
            # external changes; the engine applies them (control_state_changed).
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
        # With no device on the channel, non-plain assignments still hear
        # their host note.
        self._emit_assignment_message(
            device_id if device_id is not None else HOST, message, from_host=True
        )
        if device_id is not None:
            self.message_received.emit(device_id, message.copy())

    def _with_lock(self, operation: Callable[[], Any]) -> Any:
        with self._lock:
            return operation()

    def _configure_device_endpoints(
        self,
        device_id: str,
        input_endpoint_id: str | None,
        output_endpoint_id: str | None,
    ) -> None:
        self._endpoints._configure_device_endpoints(
            device_id, input_endpoint_id, output_endpoint_id
        )

    def _set_endpoint_connection(
        self, device_id: str, direction: str, connected: bool
    ) -> None:
        self._endpoints._set_endpoint_connection(device_id, direction, connected)

    _resolve_endpoint = staticmethod(EndpointManager._resolve_endpoint)

    def _register_assigned_devices(
        self, infos: list[MidiDeviceInfo] | None = None
    ) -> None:
        self._endpoints._register_assigned_devices(infos)

    def _send_cc(self, device_id: str, cc: int, value: int) -> None:
        self._endpoints._send_cc(device_id, cc, value)

    def _assigned_device_ids(self) -> set[str]:
        return self._endpoints._assigned_device_ids()

    def _clear_reserved_channel_reservations(self) -> None:
        self._endpoints._clear_reserved_channel_reservations()

    @property
    def _send_queue(self):
        return self._output._send_queue

    @property
    def _send_thread(self) -> threading.Thread:
        return self._output._send_thread

    def _apply_couplers(self, state: OrganState) -> None:
        self._output._apply_couplers(state)

    def _wait_for_message(
        self,
        cancel_event: threading.Event,
        *,
        message_kind: str,
        programs: list[tuple[MidiDeviceInfo, int, int]] | None = None,
    ) -> tuple[MidiDeviceInfo, list[int]] | None:
        return self._scanner._wait_for_message(
            cancel_event, message_kind=message_kind, programs=programs
        )

    def pulse_control_output(self, control_id: str) -> bool:
        """One-shot button feedback: request On then Off through the engine.

        Every confirmer of the control receives it (the engine has no
        per-device exclusion); returns False when the control is not routed.
        """
        if not is_button_control(control_id):
            return False
        self._switch_output.pulse(control_id)
        if self._engine_adapter is None:
            return False
        self._feedback.expect_pulse_echoes(control_id)
        return self._engine_adapter.pulse(control_id)

    def _emit_assignment_message(
        self, device_id: str, message: list[int], *, from_host: bool = False
    ) -> None:
        self._feedback._emit_assignment_message(
            device_id, message, from_host=from_host
        )

    def _rescan(self) -> list[MidiDeviceInfo]:
        return self._scanner._rescan()

    def _effective_info(
        self, info: MidiDeviceInfo, assigned: set[str]
    ) -> MidiDeviceInfo:
        return self._scanner._effective_info(info, assigned)

    def _owning_profile_id(self, device_id: str) -> str:
        return self._scanner._owning_profile_id(device_id)

    def _set_status(self, status: str) -> None:
        self._status = status
        self.status_changed.emit(status)
