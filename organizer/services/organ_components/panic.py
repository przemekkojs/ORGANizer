"""Panic: put every register in the model OFF, without sending anything."""
from __future__ import annotations

from organizer.models import midi_control_id
from organizer.services.organ_components.context import OrganContext


class PanicManager:
    def __init__(self, ctx: OrganContext) -> None:
        self._ctx = ctx

    def reset_registers(self) -> None:
        """Voices, couplers (default unisons too) and tremolos (and the section's
        switches) go OFF; the
        active General and Crescendo are deactivated so nothing re-enables
        them. Group switches (Fonds/Anches, Reed/Mixture) are left alone.
        Nothing is requested: the caller already put Off on the wire."""
        host = self._ctx.host
        state = self._ctx.state
        host._requests.clear_pending()
        previous_general_id = self._ctx.active_general_id
        self._ctx.active_general_id = None
        if previous_general_id is not None:
            host._general_switched_off(previous_general_id)
        host._registrations.forget()
        controller = state.crescendo
        if controller is not None:
            controller.active = False
        for voice in state.voices.values():
            if voice.locked:  # its stored state is kept
                continue
            voice.enabled = False
            voice.crescendo_enabled = False
            voice.general_enabled = None
            voice.registration_enabled = None
        for coupler in state.couplers:
            coupler.enabled = False
            coupler.crescendo_enabled = False
            coupler.general_enabled = None
        for tremolo in state.tremolos.values():
            tremolo.enabled = False
            tremolo.crescendo_enabled = False
            tremolo.general_enabled = None
            tremolo.announced = False
        for register in state.aux.values():
            register.enabled = False
            register.crescendo_enabled = False
            register.general_enabled = None
            register.announced = False
        if state.general_coupler_on:
            state.general_coupler_on = False
            host._aid_switched_off(midi_control_id("general-coupler"))
        host.release_sostenuto()
        state.refresh_cancellations()
