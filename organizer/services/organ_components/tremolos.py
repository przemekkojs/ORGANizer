"""Per-keyboard Tremolo: a model-only on/off control.

A Tremolo has no fixed protocol key and no engine route: a change applies at
once (no ``request_change``, no confirmation). Listeners (``MidiService``)
are told the control ID afterwards so that, when the control has a MIDI
assignment, the host and the assigned devices get unconfirmed state feedback.

Like a voice it has a hand register (``enabled``), a Crescendo contribution
and a General override; listeners hear only *effective* changes
(``Tremolo.is_enabled``), once each: a hand toggle under a General is
model-only, and Crescendo/General/recall differences are announced from
``announce_effective`` (called by ``flush_effective_changes``).
"""
from __future__ import annotations

import logging
import math
from collections.abc import Callable

from organizer.models import (
    TREMOLO_DEPTH_RANGE,
    TREMOLO_RATE_RANGE,
    Tremolo,
    midi_control_id,
)
from organizer.services.organ_components.context import OrganContext

logger = logging.getLogger(__name__)


def tremolo_control_id(keyboard_id: str) -> str:
    return midi_control_id("tremolo", keyboard_id)


class TremoloManager:
    def __init__(self, ctx: OrganContext) -> None:
        self._ctx = ctx
        self._listeners: list[Callable[[str], None]] = []

    def tremolo(self, keyboard_id: str) -> Tremolo:
        state = self._ctx.state
        if not any(item.object_id == keyboard_id for item in state.keyboards):
            raise ValueError(f"Keyboard {keyboard_id} was not found")
        tremolo = state.tremolos.get(keyboard_id)
        if tremolo is None:  # a state built without from_dict/add_keyboard
            tremolo = state.tremolos[keyboard_id] = Tremolo(keyboard_id)
        return tremolo

    def tremolo_enabled(self, keyboard_id: str) -> bool:
        return self.tremolo(keyboard_id).enabled

    def set_tremolo_enabled(self, keyboard_id: str, enabled: bool) -> bool:
        tremolo = self.tremolo(keyboard_id)
        enabled = bool(enabled)
        if tremolo.enabled == enabled:
            return False
        before = tremolo.is_enabled
        tremolo.enabled = enabled
        self._ctx.host.save()
        self._announce(tremolo, before)
        return True

    def set_tremolo_rate(self, keyboard_id: str, rate_hz: float | None) -> None:
        self._set_parameter(
            keyboard_id, "rate_hz", rate_hz, TREMOLO_RATE_RANGE, "rate", "Hz"
        )

    def set_tremolo_depth(self, keyboard_id: str, depth_cents: float | None) -> None:
        self._set_parameter(
            keyboard_id, "depth_cents", depth_cents,
            TREMOLO_DEPTH_RANGE, "depth", "cents",
        )

    def _set_parameter(
        self, keyboard_id: str, name: str, value: float | None,
        bounds: tuple[float, float], label: str, unit: str,
    ) -> None:
        tremolo = self.tremolo(keyboard_id)
        if value is not None:
            low, high = bounds
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or not low <= value <= high
            ):
                raise ValueError(
                    f"Tremolo {label} must be between {low} and {high} {unit}"
                )
            value = float(value)
        if getattr(tremolo, name) == value:
            return
        setattr(tremolo, name, value)
        # No listener call: a parameter is not a register state (no MIDI
        # feedback); the sound service picks it up on its next sync. Saved
        # deferred, because it is edited with a slider.
        self._ctx.host.save_profile_deferred()

    def effective_snapshot(self) -> dict[str, bool]:
        return {
            keyboard_id: tremolo.is_enabled
            for keyboard_id, tremolo in self._ctx.state.tremolos.items()
        }

    def announce_effective(self, previous: dict[str, bool]) -> None:
        """Tell listeners about tremolos whose effective state differs from
        what was last announced (or, never announced, from ``previous``)."""
        for keyboard_id, tremolo in list(self._ctx.state.tremolos.items()):
            if keyboard_id in previous or tremolo.announced is not None:
                self._announce(tremolo, bool(previous.get(keyboard_id, False)))

    def _announce(self, tremolo: Tremolo, before: bool) -> None:
        baseline = tremolo.announced if tremolo.announced is not None else before
        now = tremolo.is_enabled
        if now == baseline:
            return
        tremolo.announced = now
        self._notify(tremolo_control_id(tremolo.keyboard_id))

    def add_listener(self, listener: Callable[[str], None]) -> Callable[[], None]:
        """``listener(control_id)`` after a tremolo changed; returns an
        idempotent remover."""
        self._listeners.append(listener)

        def remove() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return remove

    def _notify(self, control_id: str) -> None:
        for listener in tuple(self._listeners):
            try:
                listener(control_id)
            except Exception:
                # LOG: logger.exception("Tremolo listener failed")
                pass  # LOG: placeholder
