"""Qt-free combination selection/recall logic shared by the Combinations tab
and the Console tab."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from organizer.models import is_default_on_coupler

MAX_COMBINATION = 9999


class CombinationController:
    def __init__(
        self,
        organ_service: Any,
        apply_states_hook: Callable[[dict, dict], None] | None = None,
        perform: Callable[[Callable[[], None]], bool] | None = None,
    ) -> None:
        self._organ = organ_service
        self._hook = apply_states_hook
        self._perform = perform or self._default_perform
        self.active: int | None = None
        self._listeners: list[Callable[[], None]] = []

    @staticmethod
    def _default_perform(action: Callable[[], None]) -> bool:
        action()
        return True

    @property
    def number(self) -> int:
        return self._organ.state.selected_combination

    def add_listener(self, callback: Callable[[], None]) -> None:
        self._listeners.append(callback)

    def _notify(self) -> None:
        for callback in list(self._listeners):
            callback()

    def _select(self, number: int) -> bool:
        ok = self._perform(lambda: self._organ.set_selected_combination(number))
        self._notify()
        return ok

    def adjust(self, delta: int, trigger: bool) -> None:
        number = min(MAX_COMBINATION, max(0, self.number + delta))
        if self._select(number) and trigger:
            self._trigger(number)

    def truncate(self, divisor: int) -> None:
        number = 0 if divisor == 0 else self.number // divisor * divisor
        self._select(number)

    def digit(self, d: int, allow_save: bool) -> bool:
        """Select the last digit, saving into that slot first when allowed.

        True when saved; a failed save keeps the selection."""
        number = self.number // 10 * 10 + d
        if allow_save:
            if not self._perform(lambda: self._organ.save_combination(number)):
                return False
        self._select(number)
        return allow_save

    def trigger_digit(self, d: int) -> None:
        number = self.number // 10 * 10 + d
        if self._select(number):
            self._trigger(number)

    def trigger(self) -> None:
        self._trigger(self.number)

    def _trigger(self, number: int) -> None:
        self.active = None
        self._notify()
        preset = self._organ.combination_states(number)
        if self._perform(
            lambda: self._apply(
                preset.voice_states, preset.coupler_states, preset.tremolo_states,
                preset.aux_states,
            )
        ):
            self.active = number
            self._notify()

    def _apply(
        self,
        voice_states: dict,
        coupler_states: dict,
        tremolo_states: dict | None = None,
        aux_states: dict | None = None,
    ) -> None:
        # The hook (window toggle sync) also syncs every tremolo toggle.
        self._organ.set_combination_states(
            voice_states, coupler_states, tremolo_states or {}, aux_states or {}
        )
        if self._hook is not None:
            self._hook(voice_states, coupler_states)

    def reset(self) -> bool:
        self.active = None
        self._notify()
        state = self._organ.state
        self._perform(lambda: self._organ.set_general_coupler(False))
        self._perform(self._organ.release_registrations)
        ok = self._perform(
            lambda: self._apply(
                {voice_id: False for voice_id in state.voices},
                {
                    coupler.key: is_default_on_coupler(coupler.key)
                    for coupler in state.couplers
                },
                {keyboard_id: False for keyboard_id in state.tremolos},
                {key: False for key in state.aux},
            )
        )
        if ok:
            self._notify()
        return ok

    def cancel(self) -> None:
        """Back to 0000 with nothing on; the slot's content is not recalled."""
        if not self._select(0):
            return
        self._perform(self._organ.release_general)
        self.reset()

    def mark_modified(self) -> None:
        if self.active is not None:
            self.active = None
            self._notify()
