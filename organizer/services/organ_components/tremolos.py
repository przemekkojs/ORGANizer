"""Per-keyboard Tremolo: a model-only on/off control.

A Tremolo has no fixed protocol key and no engine route: a change applies at
once (no ``request_change``, no confirmation). Listeners (``MidiService``)
are told the control ID afterwards so that, when the control has a MIDI
assignment, the host and the assigned devices get unconfirmed state feedback.
"""
from __future__ import annotations

import logging
from collections.abc import Callable

from organizer.models import Tremolo, midi_control_id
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
        tremolo.enabled = enabled
        self._ctx.host.save()
        self._notify(tremolo_control_id(keyboard_id))
        return True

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
                logger.exception("Tremolo listener failed")
