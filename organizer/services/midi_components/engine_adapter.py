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

Only plain (note, "same as input") assignments make a device a confirmer. The
other types route at most to the host, never awaited, on their host note.

The route table is rebuilt on the UI thread and swapped atomically, so the
confirmer resolver (called on engine threads) only reads an immutable
snapshot.
"""
from __future__ import annotations

import json
import logging
import edition
from collections.abc import Callable, Iterable
from typing import Any

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot

from midi.constants import (
    COUPLER_LOGICAL_CHANNEL,
    DEVICE_LOGICAL_CHANNELS,
    VOICE_LOGICAL_CHANNELS,
)
from midi.messages import ControlKey
from organizer.models.harmonizer_settings import harmonizer_controls
from organizer.models import (
    playing_aid_controls,
    sostenuto_controls,
    combination_controls,
    registration_controls,
    midi_control_id,
    voice_label,
)

logger = logging.getLogger(__name__)

HOST = "host"

_APPLY, _TIMEOUT, _EXTERNAL = "apply", "timeout", "external"


class _Route:
    __slots__ = ("control_id", "key", "confirmers", "label", "unawaited")

    def __init__(
        self,
        control_id: str,
        key: ControlKey,
        confirmers: frozenset[str],
        label: str,
        unawaited: frozenset[str] = frozenset(),
    ) -> None:
        self.unawaited = unawaited
        self.control_id = control_id
        self.key = key
        self.confirmers = confirmers
        self.label = label


def _all_off_messages(channels: Iterable[int]) -> list[list[int]]:
    """CC 123 (All Notes Off) and CC 120 (All Sound Off) per channel."""
    return [
        [0xB0 | (channel - 1), controller, 0]
        for channel in channels
        for controller in (123, 120)
    ]


def voice_key(voice_id: int) -> ControlKey:
    return ControlKey(
        "note", VOICE_LOGICAL_CHANNELS[0] + voice_id // 128, voice_id % 128
    )


def coupler_key(coupler: Any) -> ControlKey:
    return ControlKey("note", coupler.midi_channel, coupler.midi_note)


def build_routes(
    state: Any,
    *,
    channel_for_device: Callable[[str], int | None] = lambda device_id: None,
    owning_profile_id: Callable[[str], str] = lambda device_id: device_id,
    device_has_output: Callable[[str], bool] = lambda device_id: True,
) -> tuple[dict[ControlKey, _Route], dict[str, _Route], list[str]]:
    """Return ``(by_key, by_control_id, collision_messages)``."""
    by_key: dict[ControlKey, _Route] = {}
    by_id: dict[str, _Route] = {}
    collisions: list[str] = []

    def devices(assignment: Any) -> set[str]:
        if assignment is None or not assignment.device_ids:
            return set()  # "any device" assignments get no feedback
        # A device with a MIDI OUT configured always confirms (it is sent
        # the change and must mirror it); one without an OUT is not awaited
        # and is sent nothing.
        return {
            owner
            for owner in (owning_profile_id(item) for item in assignment.device_ids)
            if device_has_output(owner)
        }

    def add(
        control_id: str,
        key: ControlKey,
        confirmers: set[str],
        label: str,
        unawaited: frozenset[str] = frozenset(),
    ) -> None:
        if not confirmers:
            return
        if key in by_key:
            # Protocol routes are added first and win; report the loser.
            collisions.append(
                f"MIDI assignment of {label} (channel {key.channel}, "
                f"{key.kind} {key.number}) collides with {by_key[key].label}; "
                "it is ignored"
            )
            return
        route = _Route(control_id, key, frozenset(confirmers), label, unawaited)
        by_key[key] = route
        by_id[control_id] = route

    def protocol(control_id: str, key: ControlKey, label: str) -> None:
        # The host is always sent the change (and its messages are heard); it
        # is awaited only when the assignment has "receive host confirmation".
        confirmers = {HOST}
        assignment = state.midi_assignments.get(control_id)
        plain = assignment is not None and assignment.is_plain
        if plain and (
            ControlKey("note", assignment.channel, assignment.note) == key
        ):
            confirmers |= devices(assignment)
        awaited = plain and assignment.host_confirms
        add(
            control_id,
            key,
            confirmers,
            label,
            frozenset() if awaited else frozenset({HOST}),
        )

    for voice_id, voice in state.voices.items():
        protocol(midi_control_id("voice", voice_id), voice_key(voice_id), voice_label(voice))
    keyboard_names = {item.object_id: item.name for item in state.keyboards}
    for coupler in state.couplers:
        source = keyboard_names.get(coupler.source_id, "?")
        destination = keyboard_names.get(coupler.destination_id, "?")
        suffix = {-12: " Sub", 12: " Super"}.get(coupler.octave_shift, "")
        suffix += {"bass": " Bass", "melody": " Melody"}.get(coupler.mode, "")
        protocol(
            midi_control_id("coupler", *coupler.key),
            coupler_key(coupler),
            f"coupler {source}/{destination}{suffix}",
        )
    for kind, items in (
        ("Crescendo", [state.crescendo] if state.crescendo is not None else []),
        ("Swell", state.swells),
        ("General Swell", state.general_swells),
    ):
        for controller in items:
            channel = channel_for_device(controller.device_id)
            if channel is None or controller.cc is None:
                continue
            # The host is always sent the value but awaited only with
            # "receive host confirmation"; the controller's own device too
            # when it has a MIDI OUT configured (it must mirror the value).
            confirmers = {HOST}
            if device_has_output(owning_profile_id(controller.device_id)):
                confirmers.add(owning_profile_id(controller.device_id))
            add(
                midi_control_id("controller-value", kind, controller.object_id),
                ControlKey("cc", channel, controller.cc),
                confirmers,
                controller.name,
                frozenset() if controller.host_confirms else frozenset({HOST}),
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
    assigned.extend(playing_aid_controls().items())
    assigned.extend(registration_controls(state).items())
    if edition.HARMONIZER:
        assigned.extend(harmonizer_controls().items())
    assigned.extend(sostenuto_controls(state).items())
    # Cancelers silence voices toward the host: their routes never include it.
    canceler_ids = set()
    for scope, scope_label in [("general", "General")] + [
        (item.object_id, item.name) for item in state.keyboards
    ]:
        for kind, text in (
            ("reed", "Reeds off"),
            ("mixture", "Mixtures off"),
            ("anches", "Anches"),
            ("fonds", "Fonds"),
            ("couplers", "Couplers"),
            ("octaves", "Octaves"),
        ):
            control_id = midi_control_id("canceler", kind, scope)
            canceler_ids.add(control_id)
            assigned.append((control_id, f"{scope_label}: {text}"))
    for control_id, label in assigned:
        assignment = state.midi_assignments.get(control_id)
        if assignment is None or not assignment.has_host_note:
            continue
        confirmers = devices(assignment) if assignment.is_plain else set()
        if assignment.host_confirms and control_id not in canceler_ids:
            confirmers.add(HOST)
        add(
            control_id,
            ControlKey("note", assignment.channel, assignment.note),
            confirmers,
            label,
            frozenset() if assignment.is_plain else frozenset({HOST}),
        )
    return by_key, by_id, collisions


class _Routes:
    """One immutable snapshot of the route table, swapped atomically: the
    resolver (engine threads) never sees by_key and by_id out of step."""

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
    _hand_press = Signal(str, int, str)

    def __init__(
        self,
        engine: Any,
        organ_service: Any,
        *,
        channel_for_device: Callable[[str], int | None] | None = None,
        owning_profile_id: Callable[[str], str] | None = None,
        device_has_output: Callable[[str], bool] | None = None,
        routes_signature: Callable[[], Any] | None = None,
        host_available: Callable[[], bool] | None = None,
        host_optional: Callable[[], bool] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._engine = engine
        self._organ = organ_service
        # Both are called on engine threads and must only read attributes.
        self._host_available = host_available or (lambda: True)
        self._host_optional = host_optional or (lambda: False)
        self._channel_for_device = channel_for_device or (lambda device_id: None)
        self._owning_profile_id = owning_profile_id or (lambda device_id: device_id)
        self._device_has_output = device_has_output or (lambda device_id: True)
        self._routes = _Routes({}, {})
        self._routes_valid = False
        self._built_for: tuple | None = None
        self._extra_signature = routes_signature or (lambda: None)
        self._reported_collisions: set[str] = set()
        self._timed_out_labels: list[str] = []
        # Engine callbacks run on engine threads: always queue to this thread.
        self._engine_event.connect(self._dispatch, Qt.ConnectionType.QueuedConnection)
        self._engine_error.connect(
            self._dispatch_error, Qt.ConnectionType.QueuedConnection
        )
        self._hand_press.connect(
            self._apply_hand_press, Qt.ConnectionType.QueuedConnection
        )
        engine.set_control_confirmers(self._confirmers)
        set_interceptor = getattr(engine, "set_press_interceptor", None)
        if set_interceptor is not None:
            set_interceptor(self._intercept_press)
        set_unawaited = getattr(engine, "set_unawaited_confirmers", None)
        if set_unawaited is not None:
            set_unawaited(self._unawaited)
        engine.set_callbacks(
            lambda key, value: self._engine_event.emit(_APPLY, key, int(value)),
            lambda key, value: self._engine_event.emit(_TIMEOUT, key, int(value)),
            lambda key, value: self._engine_event.emit(_EXTERNAL, key, int(value)),
            lambda message: self._engine_error.emit(str(message)),
        )
        organ_service.set_change_requester(self)
        self.refresh()

    # -- routes ------------------------------------------------------------

    def invalidate(self) -> None:
        """The organ structure changed: rebuild the routes before next use.

        Engine threads only read the snapshot, so also rebuild it on the next
        event-loop turn instead of waiting for a UI-thread request."""
        self._routes_valid = False
        QTimer.singleShot(0, self._ensure_routes)

    def _signature(self) -> tuple:
        """O(1) fingerprint of the structure routes depend on; in-place edits
        that keep it (an assignment replaced, a controller's CC/device, a
        device's endpoints) call ``invalidate`` instead."""
        state = self._organ.state
        return (
            id(state),
            len(state.voices),
            len(state.keyboards),
            len(state.couplers),
            len(state.generals),
            len(state.swells),
            len(state.general_swells),
            id(state.crescendo),
            len(state.midi_assignments),
            self._extra_signature(),
        )

    def _ensure_routes(self) -> None:
        if not self._routes_valid or self._built_for != self._signature():
            self.refresh()

    def refresh(self) -> None:
        """Rebuild the route table from the current organ state (UI thread)."""
        by_key, by_id, collisions = build_routes(
            self._organ.state,
            channel_for_device=self._channel_for_device,
            owning_profile_id=self._owning_profile_id,
            device_has_output=self._device_has_output,
        )
        self._routes = _Routes(by_key, by_id)  # one atomic swap for readers
        self._routes_valid = True
        self._built_for = self._signature()
        for message in collisions:
            if message not in self._reported_collisions:
                # LOG: logger.warning("%s", message)
                self.midi_error.emit(message)
        self._reported_collisions = set(collisions)

    @property
    def _by_key(self) -> dict[ControlKey, _Route]:
        return self._routes.by_key

    @property
    def _by_id(self) -> dict[str, _Route]:
        return self._routes.by_id

    def replay_collisions(self) -> None:
        """Re-emit the current collision reports (those found while the
        adapter was being built had no listener yet)."""
        for message in sorted(self._reported_collisions):
            self.midi_error.emit(message)

    def _confirmers(self, key: ControlKey) -> set[str]:
        route = self._routes.by_key.get(key)
        return set(route.confirmers) if route is not None else set()

    def _host_skipped(self) -> bool:
        """The host ports are down and the built-in sound engine plays: the
        host is neither awaited nor sent to (engine threads too)."""
        return bool(self._host_optional()) and not self._host_available()

    def _unawaited(self, key: ControlKey) -> set[str]:
        route = self._routes.by_key.get(key)
        if route is None:
            return set()
        if self._host_skipped():
            # Not awaited, so request_change drops the missing host and the
            # change applies model-only, with no "Cannot change" error.
            return set(route.unawaited | ({HOST} & route.confirmers))
        return set(route.unawaited)

    def _targets(self, route: _Route) -> set[str]:
        targets = set(route.confirmers)
        if self._host_skipped():
            targets.discard(HOST)
        return targets

    def _intercept_press(self, key: ControlKey, value: int, device_id: str) -> bool:
        """Engine thread. Under an active General a device's voice/coupler
        press only edits the hand registers: it must not reach the host."""
        route = self._routes.by_key.get(key)
        if route is None:
            return False
        kind, _, rest = route.control_id.partition(":")
        if kind not in {"voice", "coupler"}:
            return False
        cancelled = (
            self._organ.is_voice_cancelled(json.loads(rest)[0]) if kind == "voice"
            else self._organ.is_coupler_held(route.control_id)
        )
        if self._organ.active_general_id is None and not cancelled:
            return False
        self._hand_press.emit(route.control_id, int(value), device_id)
        return True

    @Slot(str, int, str)
    def _apply_hand_press(self, control_id: str, value: int, device_id: str) -> None:
        """Record the press in the hand registers and show the pressing
        device the real (effective) state, which the General may keep as is."""
        self._safe(self._organ.set_midi_control_state, control_id, bool(value))
        route = self._by_id.get(control_id)
        send = getattr(self._engine, "send_unconfirmed", None)
        effective = self._organ.effective_control_state(control_id)
        hand = self._organ.cancelled_hand_state(control_id)
        if hand is not None:
            effective = hand  # a cancelled voice shows its hand register
        if route is not None and send is not None and effective is not None:
            send(route.key, int(effective), {device_id})

    def control_key(self, control_id: str) -> ControlKey | None:
        route = self._by_id.get(control_id)
        return route.key if route is not None else None

    def confirmers_of(self, control_id: str) -> frozenset[str] | None:
        """UI thread only (may rebuild the cached routes)."""
        self._ensure_routes()
        route = self._by_id.get(control_id)
        return route.confirmers if route is not None else None

    def control_id(self, key: ControlKey) -> str | None:
        route = self._by_key.get(key)
        return route.control_id if route is not None else None

    # -- requests (UI thread) -----------------------------------------------

    def request(self, control_id: str, value: int, previous: int | None) -> bool:
        """Request a confirmed change; False means "no confirmers, model-only"."""
        self._ensure_routes()
        route = self._by_id.get(control_id)
        if route is None:
            return False
        self._engine.request_change(route.key, int(value), previous)
        return True

    def flush(self, items: Iterable[tuple[str, int, int | None]]) -> list[str]:
        """Request every routable item; return the control IDs that were sent."""
        self._ensure_routes()
        sent: list[str] = []
        batch = []
        for control_id, value, previous in items:
            route = self._by_id.get(control_id)
            if route is None:
                continue
            batch.append((route.key, int(value), previous))
            sent.append(control_id)
        if batch:
            self._engine.flush_controls(batch)
        return sent

    def send_host(self, control_id: str, value: int) -> bool:
        """Tell only the host a control's value, without a confirmation round
        (a canceler silences a voice toward Hauptwerk, not toward devices)."""
        self._ensure_routes()
        route = self._by_id.get(control_id)
        send = getattr(self._engine, "send_unconfirmed", None)
        if route is None or send is None or self._host_skipped():
            return False
        send(route.key, int(value), {HOST})
        return True

    def send_state(self, control_id: str, value: int) -> bool:
        """Tell a control's confirmers (host and OUT devices) its current
        value, unconfirmed (startup: nothing to await, no timeout). A skipped
        host is left out; False when no target is left."""
        self._ensure_routes()
        route = self._by_id.get(control_id)
        send = getattr(self._engine, "send_unconfirmed", None)
        if route is None or send is None:
            return False
        targets = self._targets(route)
        if not targets:
            return False
        send(route.key, int(value), targets)
        return True

    def notify_off(self, control_id: str) -> bool:
        """Send Off to a control's confirmers without a confirmation round.

        Used for a General replaced by another one: its state is already
        decided by the model, so a non-echoing device must not produce a
        timeout. The engine registers the echo so it is absorbed, not
        reported as External.
        """
        self._ensure_routes()
        route = self._by_id.get(control_id)
        send = getattr(self._engine, "send_unconfirmed", None)
        if route is None or send is None:
            return False
        targets = self._targets(route)
        if not targets:
            return False
        send(route.key, 0, targets)
        return True

    def _panic_kwargs(self) -> dict[str, bool]:
        # Only pass include_host when it differs, so engines without the
        # keyword (and today's host-up calls) are untouched.
        return {"include_host": False} if self._host_skipped() else {}

    def panic_registers_off(self) -> bool:
        """Emergency Off for every possible voice key and every coupler, plus
        All Notes/Sound Off on the register channels. Blind and unconfirmed:
        the model may have diverged from the host, so nothing is looked up."""
        panic = getattr(self._engine, "panic", None)
        if panic is None:
            return False
        controls = [(voice_key(voice_id), 0) for voice_id in range(256)]
        controls += [
            (coupler_key(coupler), 0) for coupler in self._organ.state.couplers
        ]
        channels = (COUPLER_LOGICAL_CHANNEL, *VOICE_LOGICAL_CHANNELS)
        panic(
            controls=controls,
            raw=_all_off_messages(channels),
            **self._panic_kwargs(),
        )
        return True

    def panic_keyboards_off(self) -> bool:
        """Note Off for all 128 notes plus All Notes/Sound Off on every
        ordinary keyboard channel; held-note re-targets are cleared."""
        panic = getattr(self._engine, "panic", None)
        if panic is None:
            return False
        raw = []
        for channel in DEVICE_LOGICAL_CHANNELS:
            raw += [[0x80 | (channel - 1), note, 0] for note in range(128)]
        raw += _all_off_messages(DEVICE_LOGICAL_CHANNELS)
        panic(raw=raw, release_holds=True, **self._panic_kwargs())
        return True

    def pulse(self, control_id: str) -> bool:
        """One-shot button feedback: request On then Off."""
        if not self.request(control_id, 1, 0):
            return False
        self.request(control_id, 0, 1)
        return True

    # -- engine callbacks (delivered on the adapter thread) -----------------

    @Slot(str, object, int)
    def _dispatch(self, event: str, key: ControlKey, value: int) -> None:
        route = self._by_key.get(key)
        if route is None:
            self._ensure_routes()
            route = self._by_key.get(key)
        if route is None:
            # LOG: logger.debug("Ignoring %s for unmapped %s", event, key)
            return
        control_id = route.control_id
        if event == _APPLY:
            self._safe(self._organ.apply_midi_change, control_id, value, False)
            self.change_applied.emit(control_id, value)
        elif event == _EXTERNAL:
            self._safe(self._organ.apply_midi_change, control_id, value, True)
            self.external_change.emit(control_id, value)
        else:
            self._safe(self._organ.midi_change_timed_out, control_id, value)
            self.change_timed_out.emit(control_id, value)
            self._report_timeout(route.label)

    def _report_timeout(self, label: str) -> None:
        """Timeouts come in bursts (a recall, a General); report one summary
        per burst instead of one message each."""
        if not self._timed_out_labels:
            QTimer.singleShot(0, self._flush_timeouts)
        self._timed_out_labels.append(label)

    def _flush_timeouts(self) -> None:
        labels, self._timed_out_labels = self._timed_out_labels, []
        if not labels:
            return
        if len(labels) == 1:
            self.midi_error.emit(
                f"{labels[0]} was not confirmed; the change was not applied"
            )
            return
        shown = ", ".join(labels[:8]) + (", ..." if len(labels) > 8 else "")
        self.midi_error.emit(
            f"{len(labels)} changes were not confirmed and were not applied: "
            f"{shown}"
        )

    @Slot(str)
    def _dispatch_error(self, message: str) -> None:
        self.midi_error.emit(message)

    def _safe(self, operation: Callable[..., Any], *args: Any) -> None:
        try:
            operation(*args)
        except Exception as exc:  # keep the adapter alive
            # LOG: logger.exception("Applying a MIDI change failed")
            self.midi_error.emit(str(exc))
