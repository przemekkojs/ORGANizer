"""Qt adapter between ``MidiCommunicationDriver`` and ``OrganService``.

Maps instrument controls (``midi_control_id`` strings) to engine
``ControlKey``s and confirmer sets, turns ``OrganService`` change requests
into ``request_change`` calls, and turns engine callbacks (which run on
engine threads) into Qt signals emitted on the adapter's own (UI) thread.

Key mapping (CLAUDE.md protocol conventions):

- voice: Note on logical channel 14/15, note = voice ID % 128; the host always
  confirms. An assigned device confirms too, but only when its assignment
  uses that same channel/note, because the engine sends one message to every
  confirmer (no per-device translation; see the Task 9 report).
- coupler: Note on logical channel 12, note = coupler slot note; same rules.
- Swell / General Swell value: CC ``controller.cc`` on the logical channel of
  the controller's device; confirmed by the host.
- generals, controller-active, combination buttons: the assignment's
  channel/note; confirmed by the assigned devices, plus the host when
  ``host_confirms``. Without an assignment they have no confirmers and stay
  model-only.

The route table is rebuilt on the UI thread and swapped atomically, so the
confirmer resolver (called on engine threads) only reads an immutable
snapshot.
"""
from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from typing import Any

from PySide6.QtCore import QObject, Qt, Signal, Slot

from midi.constants import COUPLER_LOGICAL_CHANNEL, VOICE_LOGICAL_CHANNELS
from midi.messages import ControlKey
from organizer.models import combination_controls, midi_control_id

logger = logging.getLogger(__name__)

HOST = "host"

_APPLY, _TIMEOUT, _EXTERNAL = "apply", "timeout", "external"


class _Route:
    """``confirmers`` are awaited; ``notify`` devices (``echoes`` off) only
    receive the message unconfirmed, so they never cause a timeout."""

    __slots__ = ("control_id", "key", "confirmers", "notify", "label")

    def __init__(
        self,
        control_id: str,
        key: ControlKey,
        confirmers: frozenset[str],
        label: str,
        notify: frozenset[str] = frozenset(),
    ) -> None:
        self.control_id = control_id
        self.key = key
        self.confirmers = confirmers
        self.notify = notify
        self.label = label


def voice_key(voice_id: int) -> ControlKey:
    return ControlKey(
        "note", VOICE_LOGICAL_CHANNELS[0] + voice_id // 128, voice_id % 128
    )


def coupler_key(midi_note: int) -> ControlKey:
    return ControlKey("note", COUPLER_LOGICAL_CHANNEL, midi_note)


def build_routes(
    state: Any,
    *,
    channel_for_device: Callable[[str], int | None] = lambda device_id: None,
    owning_profile_id: Callable[[str], str] = lambda device_id: device_id,
    device_echoes: Callable[[str], bool] = lambda device_id: False,
) -> tuple[dict[ControlKey, _Route], dict[str, _Route], list[str]]:
    """Return ``(by_key, by_control_id, collision_messages)``."""
    by_key: dict[ControlKey, _Route] = {}
    by_id: dict[str, _Route] = {}
    collisions: list[str] = []

    def devices(assignment: Any) -> tuple[set[str], set[str]]:
        """(echoing devices, non-echoing devices) of an assignment."""
        if assignment is None or not assignment.device_ids:
            return set(), set()  # "any device" assignments get no feedback
        owners = {owning_profile_id(item) for item in assignment.device_ids}
        echoing = {item for item in owners if device_echoes(item)}
        return echoing, owners - echoing

    def add(
        control_id: str,
        key: ControlKey,
        confirmers: set[str],
        label: str,
        notify: set[str] = frozenset(),
    ) -> None:
        if not confirmers and not notify:
            return
        if key in by_key:
            # Protocol routes are added first and win; report the loser.
            collisions.append(
                f"MIDI assignment of {label} (channel {key.channel}, "
                f"{key.kind} {key.number}) collides with {by_key[key].label}; "
                "it is ignored"
            )
            return
        route = _Route(
            control_id, key, frozenset(confirmers), label, frozenset(notify)
        )
        by_key[key] = route
        by_id[control_id] = route

    def protocol(control_id: str, key: ControlKey, label: str) -> None:
        confirmers = {HOST}
        notify: set[str] = set()
        assignment = state.midi_assignments.get(control_id)
        if assignment is not None and (
            ControlKey("note", assignment.channel, assignment.note) == key
        ):
            echoing, silent = devices(assignment)
            confirmers |= echoing
            notify = silent
        add(control_id, key, confirmers, label, notify)

    for voice_id, voice in state.voices.items():
        protocol(midi_control_id("voice", voice_id), voice_key(voice_id), voice.name)
    for coupler in state.couplers:
        protocol(
            midi_control_id("coupler", *coupler.key),
            coupler_key(coupler.midi_note),
            f"coupler {coupler.midi_note}",
        )
    for kind, items in (
        ("Swell", state.swells),
        ("General Swell", state.general_swells),
    ):
        for controller in items:
            channel = channel_for_device(controller.device_id)
            if channel is None:
                continue
            add(
                midi_control_id("controller-value", kind, controller.object_id),
                ControlKey("cc", channel, controller.cc),
                {HOST},
                controller.name,
            )
    assigned = [
        (midi_control_id("general", general.general_id), general.name)
        for general in state.generals
    ]
    assigned.extend(
        (midi_control_id("controller-active", kind, controller.object_id), controller.name)
        for kind, controller in (
            [("Crescendo", state.crescendo)]
            + [("Swell", item) for item in state.swells]
            + [("General Swell", item) for item in state.general_swells]
        )
        if controller is not None
    )
    assigned.extend(combination_controls().items())
    for control_id, label in assigned:
        assignment = state.midi_assignments.get(control_id)
        if assignment is None:
            continue
        confirmers, notify = devices(assignment)
        if assignment.host_confirms:
            confirmers.add(HOST)
        add(
            control_id,
            ControlKey("note", assignment.channel, assignment.note),
            confirmers,
            label,
            notify,
        )
    return by_key, by_id, collisions


class _Routes:
    """One immutable snapshot of the route table (swapped atomically)."""

    __slots__ = ("by_key", "by_id")

    def __init__(
        self, by_key: dict[ControlKey, _Route], by_id: dict[str, _Route]
    ) -> None:
        self.by_key = by_key
        self.by_id = by_id


class EngineAdapter(QObject):
    change_applied = Signal(str, int)
    change_timed_out = Signal(str, int)
    external_change = Signal(str, int)
    midi_error = Signal(str)

    # Engine threads -> adapter thread (queued when emitted off-thread).
    _engine_event = Signal(str, object, int)
    _engine_error = Signal(str)

    def __init__(
        self,
        engine: Any,
        organ_service: Any,
        *,
        channel_for_device: Callable[[str], int | None] | None = None,
        owning_profile_id: Callable[[str], str] | None = None,
        device_echoes: Callable[[str], bool] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._engine = engine
        self._organ = organ_service
        self._channel_for_device = channel_for_device or (lambda device_id: None)
        self._owning_profile_id = owning_profile_id or (lambda device_id: device_id)
        self._device_echoes = device_echoes or getattr(
            organ_service, "device_echoes", lambda device_id: False
        )
        self._routes = _Routes({}, {})
        self._reported_collisions: set[str] = set()
        # Engine callbacks run on engine threads: always queue to this thread.
        self._engine_event.connect(self._dispatch, Qt.ConnectionType.QueuedConnection)
        self._engine_error.connect(
            self._dispatch_error, Qt.ConnectionType.QueuedConnection
        )
        engine.set_control_confirmers(self._confirmers)
        engine.set_callbacks(
            lambda key, value: self._engine_event.emit(_APPLY, key, int(value)),
            lambda key, value: self._engine_event.emit(_TIMEOUT, key, int(value)),
            lambda key, value: self._engine_event.emit(_EXTERNAL, key, int(value)),
            lambda message: self._engine_error.emit(str(message)),
        )
        organ_service.set_change_requester(self)
        self.refresh()

    # -- routes ------------------------------------------------------------

    @property
    def _by_key(self) -> dict[ControlKey, _Route]:
        return self._routes.by_key

    @property
    def _by_id(self) -> dict[str, _Route]:
        return self._routes.by_id

    def refresh(self) -> None:
        """Rebuild the route table from the current organ state (UI thread)."""
        by_key, by_id, collisions = build_routes(
            self._organ.state,
            channel_for_device=self._channel_for_device,
            owning_profile_id=self._owning_profile_id,
            device_echoes=self._device_echoes,
        )
        self._routes = _Routes(by_key, by_id)  # one atomic swap for readers
        for message in collisions:
            if message not in self._reported_collisions:
                logger.warning("%s", message)
                self.midi_error.emit(message)
        self._reported_collisions = set(collisions)

    def _confirmers(self, key: ControlKey) -> set[str]:
        route = self._routes.by_key.get(key)
        return set(route.confirmers) if route is not None else set()

    def confirmers_of(self, control_id: str) -> frozenset[str] | None:
        route = self._by_id.get(control_id)
        return route.confirmers if route is not None else None

    def addressed_of(self, control_id: str) -> frozenset[str]:
        """Every device the engine side sends this control to."""
        route = self._by_id.get(control_id)
        if route is None:
            return frozenset()
        return route.confirmers | route.notify

    def control_key(self, control_id: str) -> ControlKey | None:
        route = self._by_id.get(control_id)
        return route.key if route is not None else None

    def control_id(self, key: ControlKey) -> str | None:
        route = self._by_key.get(key)
        return route.control_id if route is not None else None

    # -- requests (UI thread) -----------------------------------------------

    def _notify(self, route: _Route, value: int) -> None:
        if route.notify:
            self._engine.send_unconfirmed(route.key, int(value), set(route.notify))

    def request(self, control_id: str, value: int, previous: int | None) -> bool:
        """Request a confirmed change; False means "no confirmers, model-only".

        Non-echoing devices get the value unconfirmed either way.
        """
        self.refresh()
        route = self._by_id.get(control_id)
        if route is None:
            return False
        self._notify(route, value)
        if not route.confirmers:
            return False
        self._engine.request_change(route.key, int(value), previous)
        return True

    def flush(self, items: Iterable[tuple[str, int, int | None]]) -> list[str]:
        """Request every confirmable item; return the control IDs that were sent."""
        self.refresh()
        sent: list[str] = []
        batch = []
        for control_id, value, previous in items:
            route = self._by_id.get(control_id)
            if route is None:
                continue
            self._notify(route, value)
            if not route.confirmers:
                continue
            batch.append((route.key, int(value), previous))
            sent.append(control_id)
        if batch:
            self._engine.flush_controls(batch)
        return sent

    def notify_off(self, control_id: str) -> bool:
        """Send Off to every device of a control without a confirmation round.

        Used for a General replaced by another one: its state is already
        decided by the model, so no device may produce a timeout. The engine
        registers the echo so it is absorbed, not reported as External.
        """
        self.refresh()
        route = self._by_id.get(control_id)
        if route is None:
            return False
        self._engine.send_unconfirmed(
            route.key, 0, set(route.confirmers | route.notify)
        )
        return True

    def pulse(self, control_id: str) -> bool:
        """One-shot button feedback: On then Off (requested from confirmers,
        unconfirmed to non-echoing devices)."""
        self.refresh()
        if control_id not in self._by_id:
            return False
        self.request(control_id, 1, 0)
        self.request(control_id, 0, 1)
        return True

    # -- engine callbacks (delivered on the adapter thread) -----------------

    @Slot(str, object, int)
    def _dispatch(self, event: str, key: ControlKey, value: int) -> None:
        route = self._by_key.get(key)
        if route is None:
            self.refresh()
            route = self._by_key.get(key)
        if route is None:
            logger.debug("Ignoring %s for unmapped %s", event, key)
            return
        control_id = route.control_id
        if event == _APPLY:
            self._safe(self._organ.apply_midi_change, control_id, value, False)
            self.change_applied.emit(control_id, value)
        elif event == _EXTERNAL:
            self._safe(self._organ.apply_midi_change, control_id, value, True)
            # The engine forwards to the other confirmers; non-echoing
            # devices follow unconfirmed.
            self._safe(self._notify, route, value)
            self.external_change.emit(control_id, value)
        else:
            self._safe(self._organ.midi_change_timed_out, control_id, value)
            if route.key.kind == "note":
                # Non-echoing devices got the value up front: undo it.
                self._safe(self._notify, route, 0 if value else 1)
            self.change_timed_out.emit(control_id, value)
            self.midi_error.emit(
                f"{route.label} was not confirmed; the change was not applied"
            )

    @Slot(str)
    def _dispatch_error(self, message: str) -> None:
        self.midi_error.emit(message)

    def _safe(self, operation: Callable[..., Any], *args: Any) -> None:
        try:
            operation(*args)
        except Exception as exc:  # keep the adapter alive
            logger.exception("Applying a MIDI change failed")
            self.midi_error.emit(str(exc))
