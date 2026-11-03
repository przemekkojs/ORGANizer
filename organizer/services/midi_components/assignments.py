"""MIDI control assignments: dispatch of device Note On/Off to controls.

Feedback to devices (LEDs) and echo handling belong to the confirming engine
(``MidiCommunicationDriver`` via ``EngineAdapter``): there are no echo windows
and no output polling here.
"""
import logging
import threading
from collections.abc import Callable

from midi import MidiDevice
from midi.constants import NOTE_OFF, NOTE_ON
from organizer.models import midi_control_id
from organizer.services.midi_components.context import MidiContext

# Keep the original logger name so log output and caplog filters are unchanged.
logger = logging.getLogger("organizer.services.midi_service")

# Controls whose state the engine applies itself when a device confirmer
# sends them (External/Apply). Combination buttons are actions, so they still
# go through the UI dispatch.
ENGINE_APPLIED_KINDS = frozenset(
    {"voice", "coupler", "general", "controller-active", "controller-value"}
)


class AssignmentFeedback:
    def __init__(
        self,
        context: MidiContext,
        *,
        assignment_scan_control_id: Callable[[], str | None],
        owning_profile_id: Callable[[str], str],
        assignment_message_received: Callable[[str, list[int], bool, list[str]], None],
        report_error: Callable[[str], None],
        engine_confirmers: Callable[[str], frozenset[str] | None] = (
            lambda control_id: None
        ),
    ) -> None:
        self._ctx = context
        self._get_assignment_scan_control_id = assignment_scan_control_id
        self._owning_profile_id = owning_profile_id
        self._assignment_message_received = assignment_message_received
        self._report_error = report_error
        self._engine_confirmers = engine_confirmers

    @property
    def organ_service(self):
        return self._ctx.organ_service

    @property
    def _lock(self) -> threading.RLock:
        return self._ctx.lock

    @property
    def _devices(self) -> dict[str, MidiDevice]:
        return self._ctx.devices

    @property
    def _assignment_scan_control_id(self) -> str | None:
        return self._get_assignment_scan_control_id()

    def _engine_owns(self, control_id: str, device_id: str) -> bool:
        if control_id.partition(":")[0] not in ENGINE_APPLIED_KINDS:
            return False
        confirmers = self._engine_confirmers(control_id)
        return bool(confirmers) and (
            device_id in confirmers
            or self._owning_profile_id(device_id) in confirmers
        )

    def _emit_assignment_message(
        self, device_id: str, message: list[int]
    ) -> None:
        if self._assignment_scan_control_id is not None:
            return
        if len(message) < 3 or not 0x80 <= message[0] < 0xF0:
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
        # The engine already applied (External/Apply) controls it routes with
        # this device as a confirmer; dispatching them again would re-request.
        matching = [
            control_id
            for control_id in matching
            if not self._engine_owns(control_id, device_id)
        ]
        if matching:
            self._assignment_message_received(
                device_id,
                message.copy(),
                command == NOTE_ON and velocity > 0,
                matching,
            )

    # -- device LED feedback for voices/couplers ----------------------------

    def send_state_feedback(self, control_id: str) -> None:
        """Send a voice/coupler's current state to its assigned devices.

        Called after the engine applied, rolled back or received a change.
        Devices that confirm the control through the engine already got the
        engine's message; the others (assignment key differs from the
        protocol key, so the engine cannot address them) get their own
        assignment note here. One unconfirmed message, no echo tracking: an
        echo is an input equal to the model state and changes nothing.
        """
        kind = control_id.partition(":")[0]
        if kind not in {"voice", "coupler"}:
            return
        state = self.organ_service.state
        assignment = state.midi_assignments.get(control_id)
        if assignment is None or not assignment.device_ids:
            return
        enabled = self._effective_state(control_id)
        if enabled is None:
            return
        confirmers = self._engine_confirmers(control_id) or frozenset()
        status = (NOTE_ON if enabled else NOTE_OFF) | (assignment.channel - 1)
        message = [status, assignment.note, 127 if enabled else 0]
        sent: set[str] = set()
        for device_id in assignment.device_ids:
            owner = self._owning_profile_id(device_id)
            if device_id in confirmers or owner in confirmers:
                continue
            device = self._output_device(device_id, owner)
            if device is None or device.device_id in sent:
                continue
            sent.add(device.device_id)
            try:
                device.send_message(message)
            except Exception:
                logger.warning(
                    "Could not send MIDI feedback to %s", device_id, exc_info=True
                )

    def _effective_state(self, control_id: str) -> bool | None:
        state = self.organ_service.state
        for voice_id, voice in state.voices.items():
            if control_id == midi_control_id("voice", voice_id):
                return voice.is_enabled
        for coupler in state.couplers:
            if control_id == midi_control_id("coupler", *coupler.key):
                return coupler.is_enabled
        return None

    def _output_device(self, *candidates: str) -> MidiDevice | None:
        for candidate in candidates:
            with self._lock:
                device = self._devices.get(candidate)
            if device is not None and device.output_connected:
                return device
        return None

