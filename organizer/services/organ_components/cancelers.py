"""Reed/Mixture cancelers: silence voices toward the host, keep hand registers.

``Voice.is_enabled`` already includes ``cancelled``, so every ordinary send path
respects the cancelers. This component owns the canceler flags, recomputes
``cancelled`` whenever something that influences it changes, and sends the
resulting sounding differences to the host only (unconfirmed).
"""
from __future__ import annotations

from collections.abc import Callable

from organizer.models import midi_control_id, piston_name
from organizer.services.organ_components.context import OrganContext

CANCELER_KINDS = ("reed", "mixture")
GENERAL_SCOPE = "general"
GROUP_KINDS = ("anches", "fonds", "couplers", "octaves")


class CancelerManager:
    def __init__(self, ctx: OrganContext) -> None:
        self._ctx = ctx

    # -- state ----------------------------------------------------------------

    def _check(self, kind: str, scope: str):
        if kind not in CANCELER_KINDS:
            raise ValueError(f"Unknown canceler kind: {kind}")
        if scope == GENERAL_SCOPE:
            return None
        try:
            return self._ctx.host._keyboard(scope)
        except StopIteration:
            raise ValueError(f"Keyboard {scope} was not found") from None

    def canceler_state(self, kind: str, scope: str) -> bool:
        # Anches/Fonds share the canceler control ids; their state is "on"
        # (lit, default ON) instead of "engaged".
        if kind in GROUP_KINDS:
            return self.group_state(kind, scope)
        keyboard = self._check(kind, scope)
        if keyboard is None:
            return getattr(self._ctx.state, f"general_{kind}_off")
        return getattr(keyboard, f"{kind}_off")

    def set_canceler(
        self, kind: str, scope: str, engaged: bool, confirmed: bool = False
    ) -> bool:
        if kind in GROUP_KINDS:
            return self._set_group_requested(kind, scope, engaged, confirmed)
        current = self.canceler_state(kind, scope)
        engaged = bool(engaged)
        if not confirmed and current != engaged:
            if self._ctx.host._request_change(
                midi_control_id("canceler", kind, scope), int(engaged), int(current)
            ):
                return False
        if current == engaged:
            return False

        def mutate() -> None:
            keyboard = self._check(kind, scope)
            if keyboard is None:
                setattr(self._ctx.state, f"general_{kind}_off", engaged)
            else:
                setattr(keyboard, f"{kind}_off", engaged)

        self.transition(mutate)
        return True

    def _group_owner(self, kind: str, scope: str):
        if kind not in GROUP_KINDS:
            raise ValueError(f"Unknown group kind: {kind}")
        if scope == GENERAL_SCOPE:
            return self._ctx.state, f"general_{kind}_on"
        try:
            return self._ctx.host._keyboard(scope), f"{kind}_on"
        except StopIteration:
            raise ValueError(f"Keyboard {scope} was not found") from None

    def group_state(self, kind: str, scope: str) -> bool:
        owner, attr = self._group_owner(kind, scope)
        return getattr(owner, attr)

    def _set_group_requested(
        self, kind: str, scope: str, on: bool, confirmed: bool
    ) -> bool:
        current = self.group_state(kind, scope)
        on = bool(on)
        if not confirmed and current != on:
            if self._ctx.host._request_change(
                midi_control_id("canceler", kind, scope), int(on), int(current)
            ):
                return False
        return self.set_group(kind, scope, on)

    def set_group(self, kind: str, scope: str, on: bool) -> bool:
        """Anches/Fonds switch (runtime only); the host gets the differences.
        A MIDI assignment (control id ``canceler:[kind, scope]``) confirms it."""
        on = bool(on)
        if self.group_state(kind, scope) == on:
            return False

        def mutate() -> None:
            owner, attr = self._group_owner(kind, scope)
            setattr(owner, attr, on)

        self.transition(mutate)
        return True

    def set_general_coupler(self, on: bool, confirmed: bool = False) -> bool:
        """The General Coupler (runtime only); the host gets the differences."""
        current = self._ctx.state.general_coupler_on
        on = bool(on)
        if current == on:
            return False
        if not confirmed and self._ctx.host._request_change(
                midi_control_id("general-coupler"), int(on), int(current)):
            return False
        self.transition(
            lambda: setattr(self._ctx.state, "general_coupler_on", on))
        return True

    def set_sostenuto(
        self, keyboard_id: str, on: bool, confirmed: bool = False
    ) -> bool:
        """Sostenuto (runtime only). Keyboards sharing a logical channel are
        one physical keyboard, so they change together."""
        keyboard = self._ctx.host._keyboard(keyboard_id)
        on = bool(on)
        if keyboard.sostenuto_on == on:
            return False
        if not confirmed and self._ctx.host._request_change(
                midi_control_id("sostenuto", keyboard_id), int(on), int(not on)):
            return False
        for item in self._ctx.state.keyboards:
            if item.channel == keyboard.channel:
                item.sostenuto_on = on
        return True

    def release_sostenuto(self) -> None:
        for keyboard in self._ctx.state.keyboards:
            if keyboard.sostenuto_on:
                keyboard.sostenuto_on = False
                self._ctx.host._aid_switched_off(
                    midi_control_id("sostenuto", keyboard.object_id))

    # -- recomputation --------------------------------------------------------

    def transition(self, mutate: Callable[[], None]) -> None:
        """Run ``mutate``, refresh the cancelled flags and tell the host about
        voices whose sounding state changed because of the cancellation."""
        before = {
            voice_id: (voice.is_enabled, (voice.cancelled, voice.locked))
            for voice_id, voice in self._ctx.state.voices.items()
        }
        couplers = {
            coupler.key: (
                coupler.sounds, (coupler.cancelled, coupler.general_coupled))
            for coupler in self._ctx.state.couplers
        }
        piston = piston_name(self._ctx.active_general_id)
        mutate()
        state = self._ctx.state
        state.refresh_cancellations()
        # After the cancellers (the host hears those unconfirmed, below),
        # before the piston is computed again.
        effective = self._ctx.host.effective_state_snapshot() if piston else None
        send_host = getattr(self._ctx.host._requests.requester, "send_host", None)
        if send_host is not None:
            for voice_id, voice in state.voices.items():
                old = before.get(voice_id)
                if old is None:
                    continue
                if voice.is_enabled != old[0] and (voice.cancelled, voice.locked) != old[1]:
                    send_host(midi_control_id("voice", voice_id), int(voice.is_enabled))
            for coupler in state.couplers:
                # A coupler new to the model starts silent for the host.
                old = couplers.get(coupler.key, (False, (False, False)))
                if coupler.sounds != old[0] and (
                        coupler.cancelled, coupler.general_coupled) != old[1]:
                    send_host(midi_control_id("coupler", *coupler.key), int(coupler.sounds))
        if piston:
            # Voices, footages or keyboards may have changed what it draws.
            self._ctx.host._generals.refresh_piston(effective)
        self._ctx.host.save()
