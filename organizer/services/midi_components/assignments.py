"""MIDI control assignments: dispatch, device feedback and input mirroring."""
import logging
import threading
import time
from collections.abc import Callable, Collection

from midi import MidiDevice
from midi.constants import NOTE_OFF, NOTE_ON
from organizer.models import MidiControlAssignment
from organizer.services.midi_components.context import MidiContext
from organizer.services.midi_components.helpers import (
    echo_key as _echo_key,
    note_enabled as _note_enabled,
)

# Keep the original logger name so log output and caplog filters are unchanged.
logger = logging.getLogger("organizer.services.midi_service")

MIRROR_ECHO_WINDOW_SECONDS = 0.15


class AssignmentFeedback:
    def __init__(
        self,
        context: MidiContext,
        *,
        assignment_scan_control_id: Callable[[], str | None],
        owning_profile_id: Callable[[str], str],
        assignment_message_received: Callable[[str, list[int], bool, list[str]], None],
        report_error: Callable[[str], None],
    ) -> None:
        self._ctx = context
        self._get_assignment_scan_control_id = assignment_scan_control_id
        self._owning_profile_id = owning_profile_id
        self._assignment_message_received = assignment_message_received
        self._report_error = report_error
        # (device_id, wire channel, note) -> [(sent on/off state, expiry), ...]
        self._recent_mirrors: dict[
            tuple[str, int, int], list[tuple[bool, float]]
        ] = {}
        self._control_baseline: dict[str, bool] | None = None
        self._baseline_state: object | None = None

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

    def mirror_input_message(self, device_id: str, message: list[int]) -> bool:
        with self._lock:
            device = self._devices.get(device_id)
        if device is None:
            self._report_error(
                f"Cannot mirror MIDI input: device '{device_id}' is not registered."
            )
            return False
        paired = self._output_device(device_id)
        if paired is None:
            self._report_error(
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
            self._report_error(
                f"Could not mirror MIDI input to '{device.name}': {exc}"
            )
            return False
        return True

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
            self._assignment_message_received(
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
