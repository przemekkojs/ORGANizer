"""Request/apply flow: route mutations through a confirming MIDI engine.

When a change requester (``EngineAdapter``) is attached, mutations of
controls that have confirmers become requests; the model changes only when
``apply_midi_change`` is called for a confirmed or external change. Without a
requester, or for a control without confirmers, the mutation stays
model-only (the fast path).

Each request remembers its origin so the confirmation is applied correctly:

- ``user``: apply sets the user contribution (and an Off clears Crescendo's).
- ``recall``: combination recall; apply sets the user state and clears
  Crescendo's contribution, like the model-only recall.
- ``flush``: the model already holds the value (silent update, General
  effective state); apply changes nothing, timeout restores the baseline.
"""
from __future__ import annotations

import json
from collections import deque
from typing import Any

from organizer.models import midi_control_id
from organizer.services.organ_components.context import OrganContext


class ChangeRequestManager:
    def __init__(self, ctx: OrganContext) -> None:
        self._ctx = ctx
        self.requester: Any = None
        # control_id -> FIFO of (value, origin, baseline)
        self._pending: dict[str, deque[tuple[int, str, int | None]]] = {}

    # -- requests ----------------------------------------------------------

    def request(
        self, control_id: str, value: int, previous: int | None, origin: str = "user"
    ) -> bool:
        if self.requester is None:
            return False
        if not self.requester.request(control_id, int(value), previous):
            return False
        self._pending.setdefault(control_id, deque()).append(
            (int(value), origin, previous)
        )
        return True

    def flush(
        self, items: list[tuple[str, int, int | None]], restore: bool = True
    ) -> list[str]:
        if self.requester is None or not items:
            return []
        sent = self.requester.flush(items)
        baselines = {control_id: (value, previous) for control_id, value, previous in items}
        for control_id in sent:
            value, previous = baselines[control_id]
            self._pending.setdefault(control_id, deque()).append(
                (int(value), "flush" if restore else "derived", previous)
            )
        return sent

    def flush_effective_changes(
        self,
        previous: tuple[dict[int, bool], dict[tuple[str, str, int], bool]],
    ) -> list[str]:
        """Send effective voice/coupler differences (model already updated)."""
        if self.requester is None:
            return []
        previous_voices, previous_couplers = previous
        items: list[tuple[str, int, int | None]] = []
        for voice_id, voice in self._ctx.state.voices.items():
            old = previous_voices.get(voice_id, False)
            if voice.is_enabled != old:
                items.append(
                    (midi_control_id("voice", voice_id), int(voice.is_enabled), int(old))
                )
        for coupler in self._ctx.state.couplers:
            old = previous_couplers.get(coupler.key, False)
            if coupler.is_enabled != old:
                items.append(
                    (
                        midi_control_id("coupler", *coupler.key),
                        int(coupler.is_enabled),
                        int(old),
                    )
                )
        return self.flush(items, restore=False)

    def _take(self, control_id: str, value: int) -> tuple[str, int | None] | None:
        queue = self._pending.get(control_id)
        if not queue:
            return None
        for index, (pending_value, origin, baseline) in enumerate(queue):
            if pending_value == value:
                del queue[index]
                if not queue:
                    del self._pending[control_id]
                return origin, baseline
        return None

    # -- callbacks -----------------------------------------------------------

    def apply_midi_change(self, control_id: str, value: int, external: bool) -> None:
        taken = None if external else self._take(control_id, int(value))
        origin = taken[0] if taken is not None else "user"
        if origin in ("flush", "derived"):
            return
        self._set_model(control_id, int(value), origin)

    def timed_out(self, control_id: str, value: int) -> None:
        taken = self._take(control_id, int(value))
        if taken is None:
            return
        origin, baseline = taken
        if origin == "flush" and baseline is not None:
            self._set_model(control_id, baseline, "user")

    # -- model ----------------------------------------------------------------

    def _set_model(self, control_id: str, value: int, origin: str) -> None:
        kind, _, rest = control_id.partition(":")
        parts = json.loads(rest) if rest else []
        host = self._ctx.host
        state = self._ctx.state
        enabled = bool(value)
        if kind == "voice":
            voice = state.voices.get(parts[0])
            if voice is None:
                return
            voice.enabled = enabled
            if origin == "recall" or not enabled:
                voice.crescendo_enabled = False
            host.save()
        elif kind == "coupler":
            key = (parts[0], parts[1], parts[2])
            coupler = next((c for c in state.couplers if c.key == key), None)
            if coupler is None:
                return
            coupler.enabled = enabled
            if origin == "recall" or not enabled:
                coupler.crescendo_enabled = False
            host.save()
        else:
            host._apply_assigned_midi_change(control_id, kind, parts, value)
