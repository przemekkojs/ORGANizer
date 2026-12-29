"""MIDI OUT of the assignment message types: console lamps and toggling tabs.

Plain (default) assignments are not handled here: the confirming engine and
``AssignmentFeedback`` drive them. Everything else gets unconfirmed state
feedback, sent by comparing the effective state with what was last sent
(``sync``, run on every poll).

A device's press is applied asynchronously, so right after it the model still
holds the old state; answering then would flip a toggling tab back. A pressed
control is therefore left alone while its change request is pending, at most
``HOLD_TIMEOUT``.

Runs on the UI thread only and must not take the context lock.
"""
import time
from collections.abc import Callable

from midi.switches import encode, program_change
from organizer.models import (
    MidiControlAssignment,
    combination_controls,
    midi_control_id,
)

# Longer than the engine's 1 s confirmation timeout, which normally ends a
# hold; a request that gets no callback at all must not hold a tab for ever.
HOLD_TIMEOUT = 2.0
# Fixed set, and costly to build: not rebuilt on the poll path.
_BUTTONS = frozenset(combination_controls())


def _lamp(assignment: MidiControlAssignment) -> tuple[str, int, int] | None:
    """(kind, channel, number) of the on/off message showing the state."""
    output = assignment.output
    if output is not None:
        if output.kind == "none":
            return None
        return (output.kind, output.channel, output.number)
    kind = assignment.type
    if kind in ("momentary-program", "momentary-sysex", "toggle-program"):
        return None
    return (
        kind.rpartition("-")[2], assignment.input_channel, assignment.number)


def _tab(assignment: MidiControlAssignment) -> tuple[int, int] | None:
    """(channel, program) of a toggling tab without an output override."""
    if assignment.type != "toggle-program" or assignment.output is not None:
        return None
    return (assignment.input_channel, assignment.number)


class SwitchOutputSync:
    def __init__(
        self,
        organ_service,
        send: Callable[[str, list[int]], bool],
        expect_echo: Callable[[str, list[int]], None],
        *,
        forget_echo: Callable[[str, list[int]], None] = lambda *_: None,
        owner: Callable[[str], str] = lambda device_id: device_id,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._organ = organ_service
        self._send = send
        self._expect_echo = expect_echo
        self._forget_echo = forget_echo
        self._owner = owner
        self._clock = clock
        # (device, control) -> the lamp message last sent and its state.
        self._lamps: dict[tuple[str, str], tuple] = {}
        # (device, channel, program) -> the assumed position of that tab.
        self._tabs: dict[tuple[str, int, int], bool] = {}
        # control -> deadline of the wait for its pressed change.
        self._held: dict[str, float] = {}

    def sync(self) -> None:
        """Send what differs from what was last sent."""
        assignments = [
            (control_id, assignment)
            for control_id, assignment
            in self._organ.state.midi_assignments.items()
            if not assignment.is_plain
            and assignment.device_ids
            and control_id not in _BUTTONS
        ]
        if not assignments:
            return
        states = self._states()
        owners: dict[str, str] = {}  # a lookup copies the device profiles
        for control_id, assignment in assignments:
            state = states.get(control_id)
            if state is None or self._waiting(control_id):
                continue
            self._show(control_id, assignment, state, owners)

    def pressed(self, device_id: str, control_id: str) -> None:
        """A device operated the control; call before the change is applied."""
        assignment = self._organ.state.midi_assignments.get(control_id)
        if assignment is None or assignment.is_plain:
            return
        device_id = self._owner(device_id)
        # The press may change nothing: show the lamp again.
        self._lamps.pop((device_id, control_id), None)
        tab = _tab(assignment)
        if tab is not None:
            self._flip((device_id, *tab))
        if control_id not in _BUTTONS:
            self._held[control_id] = self._clock() + HOLD_TIMEOUT

    def detected(self, device_id: str, channel: int, program: int) -> None:
        """A program change heard by Detect: if it is a toggling tab (now, or
        once the assignment is saved) the press has moved it."""
        self._flip((self._owner(device_id), channel, program))

    def pulse(self, control_id: str) -> None:
        """Action buttons: the lamp goes on, then off."""
        assignment = self._organ.state.midi_assignments.get(control_id)
        if assignment is None or assignment.is_plain:
            return
        lamp = _lamp(assignment)
        if lamp is None:
            return
        for device_id in self._devices(assignment, {}):
            if self._emit(device_id, encode(*lamp, True) + encode(*lamp, False)):
                self._lamps[(device_id, control_id)] = (lamp, False)

    def set_state(self, control_id: str, on: bool) -> None:
        """A state the model does not hold (Combinations Set mode)."""
        assignment = self._organ.state.midi_assignments.get(control_id)
        if assignment is None or assignment.is_plain:
            return
        self._show(control_id, assignment, bool(on), {})

    def reset_positions(self) -> None:
        """A profile was loaded: tabs are assumed off, lamps unknown."""
        self._tabs.clear()
        self._lamps.clear()
        self._held.clear()

    # -- internals ------------------------------------------------------------

    def _devices(
        self, assignment: MidiControlAssignment, owners: dict[str, str]
    ) -> list[str]:
        """Profiles that own the outputs of the assigned devices; ``owners``
        remembers the lookups of one pass."""
        for item in assignment.device_ids or ():
            if item not in owners:
                owners[item] = self._owner(item)
        return list(dict.fromkeys(
            owners[item] for item in assignment.device_ids or ()))

    def _flip(self, position: tuple[str, int, int]) -> None:
        self._tabs[position] = not self._tabs.get(position, False)

    def _waiting(self, control_id: str) -> bool:
        deadline = self._held.get(control_id)
        if deadline is None:
            return False
        if self._clock() < deadline and self._organ.change_pending(control_id):
            return True
        del self._held[control_id]
        return False

    def _show(
        self, control_id: str, assignment: MidiControlAssignment, on: bool,
        owners: dict[str, str],
    ) -> None:
        tab = _tab(assignment)
        lamp = _lamp(assignment)
        for device_id in self._devices(assignment, owners):
            key = (device_id, control_id)
            if tab is not None:
                position = (device_id, *tab)
                if self._tabs.get(position, False) != on and self._emit(
                    device_id, [program_change(*tab)]
                ):
                    self._tabs[position] = on
            elif lamp is not None and self._lamps.get(key) != (lamp, on):
                if self._emit(device_id, encode(*lamp, on)):
                    self._lamps[key] = (lamp, on)

    def _emit(self, device_id: str, messages: list[list[int]]) -> bool:
        for message in messages:
            # Expected first: the echo can arrive before ``send`` returns.
            self._expect_echo(device_id, message)
            if not self._send(device_id, message):
                self._forget_echo(device_id, message)
                return False
        return True

    def _states(self) -> dict[str, bool]:
        states = self._organ.midi_control_states()
        # Voices, couplers, tremolos and section switches show what really sounds.
        state = self._organ.state
        states.update(
            (midi_control_id("voice", voice_id), voice.is_enabled)
            for voice_id, voice in state.voices.items()
        )
        states.update(
            (midi_control_id("coupler", *coupler.key), coupler.is_enabled)
            for coupler in state.couplers
        )
        states.update(
            (midi_control_id("tremolo", keyboard_id), tremolo.is_enabled)
            for keyboard_id, tremolo in state.tremolos.items()
        )
        states.update(
            (midi_control_id("aux", key), register.is_enabled)
            for key, register in state.aux.items()
        )
        return states
