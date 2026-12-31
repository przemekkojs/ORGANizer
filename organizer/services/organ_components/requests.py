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
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from organizer.models import midi_control_id
from organizer.services.organ_components.context import OrganContext


class ChangeRequestManager:
    def __init__(self, ctx: OrganContext) -> None:
        self._ctx = ctx
        self.requester: Any = None
        # control_id -> FIFO of (value, origin, baseline)
        self._pending: dict[str, deque[tuple[int, str, int | None]]] = {}
        # Silent updates: group -> {control_id: last confirmed/sent value}
        # (effective value last sent, user-field value to restore on timeout)
        self._suppressed: dict[str, dict[str, tuple[int, int]]] = {}
        self._suppressed_groups: set[str] = set()

    # -- silent (suppressed) updates ------------------------------------------

    def clear_pending(self) -> None:
        """Forget in-flight requests and silent baselines (panic)."""
        self._pending.clear()
        self._suppressed.clear()
        self._suppressed_groups.clear()

    def is_suppressed(self, group: str) -> bool:
        return group in self._suppressed_groups

    def suppress(self, group: str) -> None:
        self._suppressed_groups.add(group)

    @contextmanager
    def silenced(self, group: str) -> Iterator[None]:
        """Suppress ``group`` for one call without flushing afterwards."""
        already = group in self._suppressed_groups
        self._suppressed_groups.add(group)
        try:
            yield
        finally:
            if not already:
                self._suppressed_groups.discard(group)

    def note_silent(
        self, group: str, control_id: str, baseline: int, user_baseline: int
    ) -> None:
        """Remember the last sent (effective) value and the user field."""
        self._suppressed.setdefault(group, {}).setdefault(
            control_id, (int(baseline), int(user_baseline))
        )

    def flush_suppressed(self, group: str) -> list[str]:
        self._suppressed_groups.discard(group)
        baselines = self._suppressed.pop(group, {})
        items = []
        restore = {}
        for control_id, (baseline, user_baseline) in baselines.items():
            current = self._current_value(control_id)
            if current is not None and current != baseline:
                items.append((control_id, current, baseline))
                restore[control_id] = user_baseline
        return self.flush(items, restore=restore)

    def _current_value(self, control_id: str) -> int | None:
        kind, _, rest = control_id.partition(":")
        parts = json.loads(rest) if rest else []
        state = self._ctx.state
        if kind == "voice":
            voice = state.voices.get(parts[0])
            return None if voice is None else int(voice.is_enabled)
        if kind == "coupler":
            key = tuple(parts)
            coupler = next((c for c in state.couplers if c.key == key), None)
            # held Off by C or O, or On by the General Coupler
            if coupler is None or coupler.cancelled or coupler.general_coupled:
                return None
            return int(coupler.is_enabled)
        if kind == "controller-value":
            try:
                return self._ctx.host._controller(parts[0], parts[1]).value
            except (ValueError, StopIteration):
                return None
        return None

    # -- requests ----------------------------------------------------------

    def is_pending(self, control_id: str) -> bool:
        """Whether a request for the control still awaits its outcome."""
        return bool(self._pending.get(control_id))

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
        self,
        items: list[tuple[str, int, int | None]],
        restore: dict[str, int] | None = None,
    ) -> list[str]:
        """Send model-held values. ``restore`` maps control_id to the user-field
        value written back on timeout (absent: nothing is restored)."""
        if self.requester is None or not items:
            return []
        sent = self.requester.flush(items)
        values = {control_id: value for control_id, value, _previous in items}
        previous = {control_id: prev for control_id, _value, prev in items}
        for control_id in sent:
            user_baseline = (restore or {}).get(control_id)
            # A derived change remembers the previous effective value, which
            # a timeout restores (the host never took the new one).
            self._pending.setdefault(control_id, deque()).append(
                (
                    int(values[control_id]),
                    "flush" if user_baseline is not None else "derived",
                    user_baseline
                    if user_baseline is not None
                    else previous[control_id],
                )
            )
        return sent

    def flush_effective_changes(self, previous: tuple[dict, ...]) -> list[str]:
        """Send effective voice/coupler differences (model already updated).

        ``previous`` is ``(voices, couplers[, tremolos[, aux]])``. Tremolos
        and the section's switches are model-only: their differences go to
        their listeners (assignment feedback), with or without a requester."""
        previous_voices, previous_couplers, *rest = previous
        self._ctx.host._tremolos.announce_effective(rest[0] if rest else {})
        self._ctx.host._aux.announce_effective(rest[1] if len(rest) > 1 else {})
        if self.requester is None:
            return []
        items: list[tuple[str, int, int | None]] = []
        for voice_id, voice in self._ctx.state.voices.items():
            old = previous_voices.get(voice_id, False)
            if voice.is_enabled != old:
                items.append(
                    (midi_control_id("voice", voice_id), int(voice.is_enabled), int(old))
                )
        for coupler in self._ctx.state.couplers:
            old = previous_couplers.get(coupler.key, False)
            held = coupler.cancelled or coupler.general_coupled
            if not held and coupler.is_enabled != old:
                items.append(
                    (
                        midi_control_id("coupler", *coupler.key),
                        int(coupler.is_enabled),
                        int(old),
                    )
                )
        # A difference already on its way (e.g. flushed by a General a moment
        # ago) must not be requested twice.
        items = [
            item
            for item in items
            if not (
                self._pending.get(item[0])
                and self._pending[item[0]][-1][0] == item[1]
            )
        ]
        return self.flush(items)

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
            self._set_model(control_id, baseline, "restore")
        elif origin == "derived" and baseline is not None:
            self._restore_effective(control_id, bool(baseline))

    # -- model ----------------------------------------------------------------

    def _restore_effective(self, control_id: str, enabled: bool) -> None:
        """Make a voice/coupler's effective state ``enabled`` again after a
        derived (Crescendo/General) change was not confirmed."""
        kind, _, rest = control_id.partition(":")
        parts = json.loads(rest) if rest else []
        state = self._ctx.state
        if kind == "voice":
            item = state.voices.get(parts[0])
        elif kind == "coupler":
            key = tuple(parts)
            item = next((c for c in state.couplers if c.key == key), None)
        else:
            return
        if (item is None or getattr(item, "locked", False)
                or item.is_enabled == enabled):
            return
        if getattr(item, "registration_enabled", None) is not None:
            item.registration_enabled = enabled
        elif item.general_enabled is not None:
            item.general_enabled = enabled
        elif enabled:
            item.crescendo_enabled = True
        else:
            item.crescendo_enabled = False
            item.enabled = False
        self._ctx.host.save()

    def _set_model(self, control_id: str, value: int, origin: str) -> None:
        kind, _, rest = control_id.partition(":")
        parts = json.loads(rest) if rest else []
        host = self._ctx.host
        state = self._ctx.state
        enabled = bool(value)
        if kind == "voice":
            voice = state.voices.get(parts[0])
            if voice is None or voice.locked:
                return
            voice.enabled = enabled
            if origin == "recall" or (not enabled and origin != "restore"):
                voice.crescendo_enabled = False
            # A recall confirms many controls in a row: write once, later.
            host.save_deferred()
            if enabled and voice.cancelled:
                # The host heard On for a voice a canceler silences: say Off again.
                send_host = getattr(self.requester, "send_host", None)
                if send_host is not None:
                    send_host(control_id, 0)
        elif kind == "coupler":
            key = tuple(parts)
            coupler = next((c for c in state.couplers if c.key == key), None)
            if coupler is None:
                return
            coupler.enabled = enabled
            if origin == "recall" or (not enabled and origin != "restore"):
                coupler.crescendo_enabled = False
            host.save_deferred()
            # Say again what really sounds when the host was told otherwise.
            if (enabled and coupler.cancelled) or (
                    not enabled and coupler.general_coupled
                    and not coupler.cancelled):
                send_host = getattr(self.requester, "send_host", None)
                if send_host is not None:
                    send_host(control_id, int(coupler.sounds))
        else:
            host._apply_assigned_midi_change(control_id, kind, parts, value)
