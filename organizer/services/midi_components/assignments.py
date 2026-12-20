"""MIDI control assignments: dispatch of device Note On/Off to controls.

Feedback to devices (LEDs) and echo handling belong to the confirming engine
(``MidiCommunicationDriver`` via ``EngineAdapter``): there are no echo windows
and no output polling here.
"""
import logging
import threading
import time
from collections.abc import Callable

from midi import MidiDevice
from midi.constants import NOTE_OFF, NOTE_ON
from organizer.models import (
    COMBINATION_SET_CONTROL_ID,
    combination_controls,
    midi_control_id,
)
from organizer.services.midi_components.context import MidiContext

# Keep the original logger name so log output and caplog filters are unchanged.
logger = logging.getLogger("organizer.services.midi_service")

# Controls whose state the engine applies itself when a device confirmer
# sends them (External/Apply). Combination buttons are actions, so they still
# go through the UI dispatch.
ENGINE_APPLIED_KINDS = frozenset(
    {
        "voice",
        "coupler",
        "general",
        "controller-active",
        "controller-value",
        "canceler",
    }
)


# Model-only controls with no protocol key: state feedback goes to the
# assigned devices and the host, and the host's messages toggle them.
TREMOLO_PREFIX = "tremolo:"
HOST = "host"
# A pulse's mirror comes back within milliseconds; keep the window short so a
# device that does not mirror cannot swallow a real press right after.
PULSE_ECHO_TIMEOUT = 0.25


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
        feedback_echo_timeout: float = 1.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ctx = context
        self._get_assignment_scan_control_id = assignment_scan_control_id
        self._owning_profile_id = owning_profile_id
        self._assignment_message_received = assignment_message_received
        self._report_error = report_error
        self._engine_confirmers = engine_confirmers
        self._feedback_echo_timeout = feedback_echo_timeout
        self._clock = clock
        # Untracked state feedback awaiting its possible echo:
        # (device, wire channel, note) -> [(enabled, deadline), ...]
        self._expected_feedback: dict[
            tuple[str, int, int], list[tuple[bool, float]]
        ] = {}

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
        self, device_id: str, message: list[int], *, from_host: bool = False
    ) -> None:
        """Dispatch a device's Note On/Off to the controls assigned to it.

        ``from_host``: a host message attributed to the device on its logical
        channel; tremolos are skipped (``host_message`` handles them)."""
        if self._assignment_scan_control_id is not None:
            return
        if len(message) < 3 or not 0x80 <= message[0] < 0xF0:
            return
        command = message[0] & 0xF0
        if command not in {NOTE_ON, NOTE_OFF}:
            return
        if self._consume_feedback_echo(device_id, message):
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
            and not (from_host and control_id.startswith(TREMOLO_PREFIX))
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
        if matching and command == NOTE_ON and velocity > 0 and not from_host:
            # A confirming device that pressed a combination button is sent the
            # value back (the origin is told last) and mirrors it: that mirror
            # is not another press.
            for control_id in matching:
                if (control_id in combination_controls()
                        and control_id != COMBINATION_SET_CONTROL_ID):
                    self._expect_origin_echo(control_id, device_id, channel, note)
        if matching:
            self._assignment_message_received(
                device_id,
                message.copy(),
                command == NOTE_ON and velocity > 0,
                matching,
            )

    # -- device LED feedback for voices/couplers ----------------------------

    def send_state_feedback(self, control_id: str) -> None:
        """Send a voice/coupler/tremolo's current state to its assigned devices.

        Voices/couplers: called after the engine applied, rolled back or
        received a change. Devices that confirm the control through the
        engine already got the engine's message; the others (assignment key
        differs from the protocol key, so the engine cannot address them) get
        their own assignment note here. Tremolo: called after every
        (model-only) change; it has no protocol key, so the host is sent the
        assignment note too (also for "any device" assignments). One
        unconfirmed message each, expected back once as an echo.
        """
        kind = control_id.partition(":")[0]
        if kind not in {"voice", "coupler", "tremolo"}:
            return
        state = self.organ_service.state
        assignment = state.midi_assignments.get(control_id)
        if assignment is None:
            return
        to_host = kind == "tremolo"
        if not assignment.device_ids and not to_host:
            return
        enabled = self._effective_state(control_id)
        if enabled is None:
            return
        confirmers = (
            frozenset() if to_host else self._engine_confirmers(control_id)
        ) or frozenset()
        status = (NOTE_ON if enabled else NOTE_OFF) | (assignment.channel - 1)
        message = [status, assignment.note, 127 if enabled else 0]
        if to_host:
            self._send_to_host(message)
        sent: set[str] = set()
        for device_id in assignment.device_ids or ():
            owner = self._owning_profile_id(device_id)
            if device_id in confirmers or owner in confirmers:
                continue
            device = self._output_device(device_id, owner)
            if device is None or device.device_id in sent:
                continue
            sent.add(device.device_id)
            self._expect_feedback_echo(device.device_id, message)
            try:
                device.send_message(message)
            except Exception:
                self._consume_feedback_echo(device.device_id, message)
                # LOG: logger.warning(
                # LOG:     "Could not send MIDI feedback to %s", device_id, exc_info=True
                # LOG: )

    def _send_to_host(self, message: list[int]) -> None:
        """Unconfirmed: Hauptwerk mirrors it, ``host_message`` absorbs that."""
        self._expect_feedback_echo(HOST, message)
        try:
            self._ctx.driver.send_virtual_message(message)
        except Exception:
            self._consume_feedback_echo(HOST, message)
            # LOG: logger.warning("Could not send MIDI feedback to the host", exc_info=True)

    def host_message(self, message: list[int]) -> bool:
        """A message from the host (Input port). Returns True when it was the
        echo of our own tremolo feedback (consumed); otherwise a Note On/Off
        on a tremolo's assigned channel/note is dispatched to it."""
        if self._assignment_scan_control_id is not None:
            return False
        if len(message) < 3 or message[0] & 0xF0 not in {NOTE_ON, NOTE_OFF}:
            return False
        if self._consume_feedback_echo(HOST, message):
            return True
        channel = (message[0] & 0x0F) + 1
        note, velocity = message[1], message[2]
        valid_control_ids = self.organ_service.midi_control_ids()
        matching = [
            control_id
            for control_id, assignment
            in self.organ_service.state.midi_assignments.items()
            if control_id.startswith(TREMOLO_PREFIX)
            and control_id in valid_control_ids
            and assignment.channel == channel
            and assignment.note == note
        ]
        if matching:
            self._assignment_message_received(
                HOST,
                message.copy(),
                message[0] & 0xF0 == NOTE_ON and velocity > 0,
                matching,
            )
        return False

    def _effective_state(self, control_id: str) -> bool | None:
        state = self.organ_service.state
        for voice_id, voice in state.voices.items():
            if control_id == midi_control_id("voice", voice_id):
                return voice.is_enabled
        for coupler in state.couplers:
            if control_id == midi_control_id("coupler", *coupler.key):
                return coupler.is_enabled
        for keyboard_id, tremolo in state.tremolos.items():
            if control_id == midi_control_id("tremolo", keyboard_id):
                return tremolo.is_enabled
        return None

    def _output_device(self, *candidates: str) -> MidiDevice | None:
        for candidate in candidates:
            with self._lock:
                device = self._devices.get(candidate)
            if device is not None and device.output_connected:
                return device
        return None

    # -- absorbing echoes of our own state feedback ---------------------------
    #
    # State feedback goes to devices that are not engine confirmers, so the
    # engine cannot absorb their echo. Each sent message is expected once,
    # until the confirmation timeout: an input equal to it (same device, wire
    # channel, note and on/off) is consumed instead of dispatched. Only
    # messages we actually sent are matched; an input of the other value
    # drops the key's expectations (the device evidently does not echo), so
    # a real press is never eaten after a press in between. A repeated press
    # equal to the state just fed back is absorbed, which is a no-op anyway.

    def _feedback_key(self, device_id: str, message: list[int]) -> tuple[str, int, int]:
        return (self._owning_profile_id(device_id), message[0] & 0x0F, message[1])

    @staticmethod
    def _is_on(message: list[int]) -> bool:
        return message[0] & 0xF0 == NOTE_ON and message[2] > 0

    def expect_pulse_echoes(self, control_id: str) -> None:
        """Absorb the mirror of a one-shot pulse (On, then Off) per receiver.

        A confirming device (and the host, whose mirror is attributed to the
        device on that logical channel) sends the pulse straight back; without
        this the mirrored Note On would be dispatched as a new press, run the
        control's action again and pulse again - endlessly."""
        assignment = self.organ_service.state.midi_assignments.get(control_id)
        if assignment is None or not assignment.device_ids:
            return
        confirmers = self._engine_confirmers(control_id) or frozenset()
        receivers = 1 + (1 if HOST in confirmers else 0)
        on = [NOTE_ON | (assignment.channel - 1), assignment.note, 127]
        off = [NOTE_OFF | (assignment.channel - 1), assignment.note, 0]
        for device_id in assignment.device_ids:
            if not (device_id in confirmers
                    or self._owning_profile_id(device_id) in confirmers):
                continue
            for _ in range(receivers):
                self._expect_feedback_echo(
                    device_id, on, timeout=PULSE_ECHO_TIMEOUT)
                self._expect_feedback_echo(
                    device_id, off, timeout=PULSE_ECHO_TIMEOUT)

    def _expect_origin_echo(self, control_id: str, device_id: str,
                            channel: int, note: int) -> None:
        confirmers = self._engine_confirmers(control_id) or frozenset()
        if not (device_id in confirmers
                or self._owning_profile_id(device_id) in confirmers):
            return
        self._expect_feedback_echo(
            device_id, [NOTE_ON | (channel - 1), note, 127],
            timeout=PULSE_ECHO_TIMEOUT)

    def _expect_feedback_echo(self, device_id: str, message: list[int],
                              timeout: float | None = None) -> None:
        now = self._clock()
        with self._lock:
            self._prune_feedback(now)
            self._expected_feedback.setdefault(
                self._feedback_key(device_id, message), []
            ).append((self._is_on(message),
                      now + (self._feedback_echo_timeout
                             if timeout is None else timeout)))

    def _consume_feedback_echo(self, device_id: str, message: list[int]) -> bool:
        key = self._feedback_key(device_id, message)
        enabled = self._is_on(message)
        with self._lock:
            self._prune_feedback(self._clock())
            entries = self._expected_feedback.get(key)
            if not entries:
                return False
            for index, (expected, _deadline) in enumerate(entries):
                if expected == enabled:
                    del entries[index]
                    if not entries:
                        del self._expected_feedback[key]
                    return True
            # A different value is a real press: the device is not echoing
            # these, so stop expecting them (a later press must not be eaten).
            del self._expected_feedback[key]
        return False

    def _prune_feedback(self, now: float) -> None:
        for key in [
            key
            for key, entries in self._expected_feedback.items()
            if not any(deadline > now for _value, deadline in entries)
        ]:
            del self._expected_feedback[key]
        for key, entries in self._expected_feedback.items():
            entries[:] = [item for item in entries if item[1] > now]

