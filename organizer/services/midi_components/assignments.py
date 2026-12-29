"""MIDI control assignments: dispatch of device messages to controls.

Note assignments match Note On/Off; the other message types (see
``midi.switches``) are decoded and interpreted here, and the driver is told
through ``consumes`` not to forward them as keyboard notes.

Feedback to devices (LEDs) and echo handling belong to the confirming engine
(``MidiCommunicationDriver`` via ``EngineAdapter``): there are no echo windows
and no output polling here.
"""
import logging
import threading
import time
from collections.abc import Callable

from midi import MidiDevice
from midi.constants import (
    CONTROL_CHANGE,
    NOTE_OFF,
    NOTE_ON,
    PROGRAM_CHANGE,
    STATUS_CHANNEL_MASK,
    STATUS_COMMAND_MASK,
)
from midi.switches import (
    DATA_LSB_CC,
    DATA_MSB_CC,
    DEFAULT_TYPE,
    NRPN_LSB_CC,
    NRPN_MSB_CC,
    SYSEX_START,
    Debouncer,
    SwitchDecoder,
    interpret,
)
from organizer.models import (
    COMBINATION_SET_CONTROL_ID,
    MidiControlAssignment,
    combination_controls,
    is_button_control,
    midi_control_id,
)
from organizer.services.midi_components.context import MidiContext
from organizer.services.midi_components.scanner import owning_profile_id

# Keep the original logger name so log output and caplog filters are unchanged.
logger = logging.getLogger("organizer.services.midi_service")

# Routed by their protocol key, never by the assignment note.
PROTOCOL_ROUTED_KINDS = frozenset({"voice", "coupler"})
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
        "piston",
        "general-coupler",
        "sostenuto",
    }
)


# Model-only controls with no protocol key (the Tremolo, the Floating Division
# and accessory switches): state feedback goes to the assigned devices and the
# host, and the host's messages toggle them.
MODEL_ONLY_KINDS = ("tremolo", "aux")
MODEL_ONLY_PREFIXES = tuple(f"{kind}:" for kind in MODEL_ONLY_KINDS)
HOST = "host"
# A pulse's mirror comes back within milliseconds; keep the window short so a
# device that does not mirror cannot swallow a real press right after.
PULSE_ECHO_TIMEOUT = 0.25
# How long the second reader of a recognised typed echo may take to see it
# (the UI thread can stall well beyond the echo window itself).
_ECHO_PICKUP_TIMEOUT = 5.0
# The two readers of every device message.
_FILTER = "filter"  # input thread: keep it away from the host
_DISPATCH = "dispatch"  # UI thread: do not operate the control

_NRPN_CCS = (NRPN_MSB_CC, NRPN_LSB_CC, DATA_MSB_CC, DATA_LSB_CC)


def _listened(assignment: MidiControlAssignment) -> list[tuple]:
    """Signatures of the device messages a non-plain assignment takes: the
    input of the other types (a note input keeps its pass-through), and what
    an output override sends (the device may send it back)."""
    kind = assignment.type
    if kind == DEFAULT_TYPE:
        signatures = []
    elif kind == "momentary-sysex":
        signatures = [("sysex", assignment.sysex)]
    else:
        family = "program" if kind.endswith("program") else kind.rpartition("-")[2]
        channel, number = assignment.input_channel, assignment.number
        signatures = [
            ("nrpn", channel) if family == "nrpn" else (family, channel, number)
        ]
    output = assignment.output
    if output is not None and output.kind == "note":
        signatures.append(("note", output.channel, output.number))
    elif output is not None and output.kind == "nrpn":
        signatures.append(("nrpn", output.channel))
    return signatures


def _add_devices(
    snapshot: dict, signature: tuple, devices: frozenset[str] | None
) -> None:
    """Widen ``signature`` to ``devices``; ``None`` (any device) wins."""
    known = snapshot.get(signature, frozenset())
    snapshot[signature] = (
        None if devices is None or known is None else known | devices
    )


def _takes(snapshot: dict, signature: tuple, device_id: str) -> bool:
    devices = snapshot.get(signature, frozenset())
    return devices is None or device_id in devices


def _signatures(message: list[int]) -> list[tuple]:
    """The signatures a raw device message can match."""
    if not message:
        return []
    status = message[0]
    if status == SYSEX_START:
        return [("sysex", bytes(message).hex(" "))]
    command = status & STATUS_COMMAND_MASK
    channel = (status & STATUS_CHANNEL_MASK) + 1
    if command == PROGRAM_CHANGE and len(message) >= 2:
        return [("program", channel, message[1])]
    if len(message) < 3:
        return []
    if command in (NOTE_ON, NOTE_OFF):
        return [("note", channel, message[1])]
    if command == CONTROL_CHANGE:
        signatures = [("cc", channel, message[1])]
        if message[1] in _NRPN_CCS:
            signatures.append(("nrpn", channel))
        return signatures
    return []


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
        # NRPN assembly per device, and contact bounce of momentary switches.
        self._decoders: dict[str, SwitchDecoder] = {}
        self._debouncer = Debouncer(clock=lambda: self._clock())
        # Signature -> devices (None: any): what is taken, and the note
        # inputs that pass through anyway. Replaced as a whole on the UI
        # thread, only read by the input thread.
        self._filter: tuple[dict, dict] = ({}, {})
        # Echoes expected of typed feedback, exact messages:
        # [deadline, device IDs, message, readers still to see it].
        # Its own lock: the input thread and every poll use it.
        self._echoes: list[list] = []
        self._echo_lock = threading.Lock()
        # A device operated a switch of another type (before it is applied).
        self.switch_pressed: Callable[[str, str], None] = lambda *_: None
        # Whether the Combinations Set mode is on (for switches that toggle it).
        self.combination_set_state: Callable[[], bool] = lambda: False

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

    # -- what the driver must not forward ------------------------------------

    def refresh_filter(self) -> None:
        """Rebuild the snapshot ``consumes`` reads (UI thread).

        Never takes the context lock: the rescan job holds it for its whole
        run, and this is called from the UI poll. Owners come from a copy of
        the device infos; the job's completion rebuilds again."""
        assignments = tuple(self.organ_service.state.midi_assignments.items())
        taken: dict[tuple, frozenset[str] | None] = {}
        passed: dict[tuple, frozenset[str] | None] = {}
        # Called on every poll: do nothing costly for an all-note console.
        if any(not assignment.is_plain for _, assignment in assignments):
            infos = self._ctx.infos.copy()
            valid_control_ids = self.organ_service.midi_control_ids()
            for control_id, assignment in assignments:
                if control_id not in valid_control_ids:
                    continue
                devices = None
                if assignment.device_ids is not None:
                    devices = frozenset(assignment.device_ids) | {
                        owning_profile_id(infos, item)
                        for item in assignment.device_ids
                    }
                if assignment.type == DEFAULT_TYPE:
                    _add_devices(
                        passed,
                        ("note", assignment.channel, assignment.note),
                        devices,
                    )
                if not assignment.is_plain:
                    for signature in _listened(assignment):
                        _add_devices(taken, signature, devices)
        self._filter = (taken, passed)

    def consumes(self, device_id: str, message: list[int]) -> bool:
        """Driver filter (input thread): the message belongs to a switch of
        another type, so it is not a keyboard note; or it is the echo of
        feedback sent to one."""
        if self._take_echo(_FILTER, device_id, message):
            return True
        taken, passed = self._filter
        if not taken:
            return False
        return any(
            _takes(taken, signature, device_id)
            and not _takes(passed, signature, device_id)
            for signature in _signatures(message)
        )

    # -- echoes of typed feedback ---------------------------------------------

    def expect_echo(self, device_id: str, message: list[int]) -> None:
        """``message`` is about to be sent to ``device_id``; absorb it if it
        comes back within ``PULSE_ECHO_TIMEOUT``, on that device or on an
        input-only device paired with it."""
        infos = self._ctx.infos.copy()  # no context lock: called on polls
        devices = {device_id} | {
            item for item in infos
            if owning_profile_id(infos, item) == device_id
        }
        with self._echo_lock:
            self._echoes.append([
                self._clock() + PULSE_ECHO_TIMEOUT, devices, list(message),
                {_FILTER, _DISPATCH},
            ])

    def forget_echo(self, device_id: str, message: list[int]) -> None:
        """The message expected last was not sent after all."""
        with self._echo_lock:
            for index in range(len(self._echoes) - 1, -1, -1):
                _, devices, expected, _ = self._echoes[index]
                if device_id in devices and expected == message:
                    del self._echoes[index]
                    return

    def _take_echo(
        self, reader: str, device_id: str, message: list[int]
    ) -> bool:
        if not self._echoes:
            return False
        with self._echo_lock:
            now = self._clock()
            self._echoes = [item for item in self._echoes if item[0] > now]
            for item in self._echoes:
                _, devices, expected, readers = item
                if (reader in readers and device_id in devices
                        and expected == message):
                    readers.discard(reader)
                    if readers:
                        item[0] = now + _ECHO_PICKUP_TIMEOUT
                    else:
                        self._echoes.remove(item)
                    return True
        return False

    def reset_decoders(self) -> None:
        """Forget half-received NRPNs and bounce memory (inputs reopen)."""
        self._decoders = {}
        self._debouncer = Debouncer(clock=lambda: self._clock())

    # -- dispatch -----------------------------------------------------------

    def _authorised(
        self, assignment: MidiControlAssignment, device_id: str
    ) -> bool:
        return (
            assignment.device_ids is None
            or device_id in assignment.device_ids
            or device_id in {
                self._owning_profile_id(item)
                for item in assignment.device_ids
            }
        )

    def _emit_assignment_message(
        self, device_id: str, message: list[int], *, from_host: bool = False
    ) -> None:
        """Dispatch a device message to the controls assigned to it.

        ``from_host``: a host message attributed to the device on its logical
        channel (``HOST`` when no device is on it). Only notes count, read as
        on/off; non-plain assignments match their host note whatever their
        devices; model-only controls are skipped (``host_message`` handles them), and so
        are controls the engine applies from that very note (not voices or
        couplers: their host route is the protocol key)."""
        if not from_host and self._take_echo(_DISPATCH, device_id, message):
            return
        if self._assignment_scan_control_id is not None:
            return
        # Decoded before any length check: a program change is two bytes.
        decoder = (
            SwitchDecoder() if from_host
            else self._decoders.setdefault(device_id, SwitchDecoder())
        )
        event = decoder.feed(message)
        if event is None:
            return
        is_note = event.kind in {"note_on", "note_off"}
        if is_note:
            if self._consume_feedback_echo(device_id, message):
                return
            if not (0 <= event.number <= 127 and 0 <= event.value <= 127):
                return
        elif from_host:
            return
        note_action = (
            "on" if event.kind == "note_on" and event.value > 0 else "off"
        )
        valid_control_ids = self.organ_service.midi_control_ids()
        matching: list[tuple[str, MidiControlAssignment, str]] = []
        for control_id, assignment in (
            self.organ_service.state.midi_assignments.items()
        ):
            if control_id not in valid_control_ids or (
                from_host and control_id.startswith(MODEL_ONLY_PREFIXES)
            ):
                continue
            host_note = from_host and not assignment.is_plain
            if not host_note and (
                device_id == HOST or not self._authorised(assignment, device_id)
            ):
                continue
            if from_host or assignment.type == DEFAULT_TYPE:
                action = (
                    note_action
                    if is_note
                    and assignment.channel == event.channel
                    and assignment.note == event.number
                    else None
                )
            else:
                action = interpret(
                    assignment.type,
                    assignment.input_channel,
                    assignment.number,
                    assignment.sysex,
                    event,
                )
            if action is not None:
                matching.append((control_id, assignment, action))
        # The engine already applied (External/Apply) controls it routes with
        # this device as a confirmer; dispatching them again would re-request.
        # A host message is also the engine's when it routes the control to the
        # host by this note: a late mirror of our own message would otherwise
        # count as a new "on" (two exclusive Generals then switch for ever).
        # Voices and couplers are routed by their protocol key, and host
        # messages on those channels never get here.
        matching = [
            item for item in matching
            if (
                from_host
                and item[0].partition(":")[0] in PROTOCOL_ROUTED_KINDS
            ) or not (
                self._engine_owns(item[0], device_id)
                or (from_host and self._engine_owns(item[0], HOST))
            )
        ]
        if not from_host and any(
            assignment.type.startswith("momentary-")
            or assignment.type == "toggle-program"
            for _, assignment, _ in matching
        ):
            if not self._debouncer.accept((device_id, event)):
                matching = [
                    item for item in matching
                    if not (item[1].type.startswith("momentary-")
                            or item[1].type == "toggle-program")
                ]
        groups: dict[bool, list[str]] = {}
        states: dict[str, bool] | None = None
        for control_id, assignment, action in matching:
            if control_id == COMBINATION_SET_CONTROL_ID:
                # A switch, not a button: it has an off position.
                enabled = (
                    not self.combination_set_state()
                    if action == "toggle" else action == "on"
                )
            elif is_button_control(control_id):
                if action == "off" and not assignment.is_plain:
                    continue
                enabled = action != "off"
                # A confirming device that pressed a combination button is
                # sent the value back (the origin is told last) and mirrors
                # it: that mirror is not another press.
                if enabled and assignment.is_plain and not from_host:
                    self._expect_origin_echo(
                        control_id, device_id, event.channel, event.number)
            elif action == "toggle":
                if states is None:
                    states = self.organ_service.midi_control_states()
                enabled = not states[control_id]
            else:
                enabled = action == "on"
            groups.setdefault(enabled, []).append(control_id)
            if not from_host and not assignment.is_plain:
                self.switch_pressed(device_id, control_id)
        for enabled, control_ids in groups.items():
            self._assignment_message_received(
                device_id, message.copy(), enabled, control_ids
            )

    # -- device LED feedback for voices/couplers ----------------------------

    def send_state_feedback(self, control_id: str) -> None:
        """Send a voice/coupler/model-only control's state to its assigned
        devices.

        Voices/couplers: called after the engine applied, rolled back or
        received a change. Devices that confirm the control through the
        engine already got the engine's message; the others (assignment key
        differs from the protocol key, so the engine cannot address them) get
        their own assignment note here. Model-only: called after every
        (model-only) change; it has no protocol key, so the host is sent the
        assignment note too (also for "any device" assignments). One
        unconfirmed message each, expected back once as an echo.
        """
        kind = control_id.partition(":")[0]
        if kind not in {"voice", "coupler", *MODEL_ONLY_KINDS}:
            return
        state = self.organ_service.state
        assignment = state.midi_assignments.get(control_id)
        if assignment is None:
            return
        to_host = kind in MODEL_ONLY_KINDS
        if not assignment.is_plain and not (to_host and assignment.has_host_note):
            return  # feedback to the devices of other types is not a note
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
        if not assignment.is_plain:
            return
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
            if control_id.startswith(MODEL_ONLY_PREFIXES)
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
        for key, register in state.aux.items():
            if control_id == midi_control_id("aux", key):
                return register.is_enabled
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
        if assignment is None:
            return
        confirmers = self._engine_confirmers(control_id) or frozenset()
        if not assignment.is_plain:
            # No device is sent the pulse; only the host mirrors it back.
            if assignment.has_host_note and HOST in confirmers:
                for status, value in ((NOTE_ON, 127), (NOTE_OFF, 0)):
                    self._expect_feedback_echo(
                        HOST,
                        [status | (assignment.channel - 1),
                         assignment.note, value],
                        timeout=PULSE_ECHO_TIMEOUT)
            return
        if not assignment.device_ids:
            return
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

