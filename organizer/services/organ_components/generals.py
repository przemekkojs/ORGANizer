"""Register generals: create/rename/edit/trigger/delete and route sync."""
from organizer.models import (
    RegisterGeneral,
    is_default_on_coupler,
    midi_control_id,
    piston_name,
    piston_registration,
)
from organizer.services.organ_components.context import OrganContext
from organizer.services.organ_components.helpers import new_id, required_name


def general_control_id(general_id: str) -> str:
    """The MIDI control of a General or of a fixed piston."""
    name = piston_name(general_id)
    if name is None:
        return midi_control_id("general", general_id)
    return midi_control_id("piston", name)


class GeneralManager:
    def __init__(self, ctx: OrganContext) -> None:
        self._ctx = ctx

    def create_general(self, name: str = "General") -> RegisterGeneral:
        general = RegisterGeneral(
            general_id=new_id(),
            name=required_name(name),
            voice_states={voice_id: False for voice_id in self._ctx.state.voices},
            coupler_states={
                coupler.key: is_default_on_coupler(coupler.key)
                for coupler in self._ctx.state.couplers
            },
            tremolo_states={
                keyboard.object_id: False for keyboard in self._ctx.state.keyboards
            },
            aux_states={key: False for key in self._ctx.state.aux},
        )
        self._ctx.state.generals.append(general)
        try:
            self._ctx.host._save_generals()
        except Exception:
            self._ctx.state.generals.remove(general)
            raise
        return general

    def rename_general(self, general_id: str, name: str) -> None:
        general = self._general(general_id)
        previous_name = general.name
        general.name = required_name(name)
        try:
            self._ctx.host._save_generals()
        except Exception:
            general.name = previous_name
            raise

    def set_general_voice_state(
        self, general_id: str, voice_id: int, enabled: bool
    ) -> None:
        general = self._general(general_id)
        self._ctx.host._voice(voice_id)
        had_state = voice_id in general.voice_states
        previous = general.voice_states.get(voice_id, False)
        general.voice_states[voice_id] = bool(enabled)
        try:
            self._ctx.host._save_generals()
        except Exception:
            if had_state:
                general.voice_states[voice_id] = previous
            else:
                general.voice_states.pop(voice_id, None)
            raise

    def set_general_coupler_state(
        self,
        general_id: str,
        key: tuple[str, str, int],
        enabled: bool,
    ) -> None:
        general = self._general(general_id)
        if not any(coupler.key == key for coupler in self._ctx.state.couplers):
            raise ValueError("Coupler was not found")
        had_state = key in general.coupler_states
        previous = general.coupler_states.get(key, False)
        general.coupler_states[key] = bool(enabled)
        try:
            self._ctx.host._save_generals()
        except Exception:
            if had_state:
                general.coupler_states[key] = previous
            else:
                general.coupler_states.pop(key, None)
            raise

    def set_general_tremolo_state(
        self, general_id: str, keyboard_id: str, enabled: bool
    ) -> None:
        general = self._general(general_id)
        if not any(
            keyboard.object_id == keyboard_id for keyboard in self._ctx.state.keyboards
        ):
            raise ValueError("Keyboard was not found")
        had_state = keyboard_id in general.tremolo_states
        previous = general.tremolo_states.get(keyboard_id, False)
        general.tremolo_states[keyboard_id] = bool(enabled)
        try:
            self._ctx.host._save_generals()
        except Exception:
            if had_state:
                general.tremolo_states[keyboard_id] = previous
            else:
                general.tremolo_states.pop(keyboard_id, None)
            raise

    def set_general_aux_state(
        self, general_id: str, key: str, enabled: bool
    ) -> None:
        general = self._general(general_id)
        if key not in self._ctx.state.aux:
            raise ValueError(f"Switch {key} was not found")
        had_state = key in general.aux_states
        previous = general.aux_states.get(key, False)
        general.aux_states[key] = bool(enabled)
        try:
            self._ctx.host._save_generals()
        except Exception:
            if had_state:
                general.aux_states[key] = previous
            else:
                general.aux_states.pop(key, None)
            raise

    def trigger_general(self, general_id: str) -> str | None:
        self.set_general_active(general_id, self._ctx.active_general_id != general_id)
        return self._ctx.active_general_id

    def set_general_active(
        self, general_id: str, enabled: bool, *, confirmed: bool = False
    ) -> bool:
        enabled = bool(enabled)
        if not confirmed:
            if enabled:
                self._general(general_id)
            active_id = self._ctx.active_general_id
            if (active_id == general_id) != enabled:
                # The previously active General's Off is sent once this
                # activation is applied (see below), not requested here.
                if self._ctx.host._request_change(
                    general_control_id(general_id),
                    int(enabled),
                    int(not enabled),
                ):
                    return False
        previous = self._ctx.host.effective_state_snapshot()
        if enabled:
            self._general(general_id)
            new_active_id = general_id
        else:
            new_active_id = (
                None if self._ctx.active_general_id == general_id
                else self._ctx.active_general_id
            )
        if new_active_id == self._ctx.active_general_id:
            return False
        replaced_id = self._ctx.active_general_id if enabled else None
        self._ctx.active_general_id = new_active_id
        if enabled:  # the last pressed wins
            self._ctx.host._registrations.forget()
        if replaced_id is not None:
            # Generals are exclusive, whichever side switched: tell the
            # replaced General's devices it is off.
            self._ctx.host._general_switched_off(replaced_id)
        self._apply_active_general()
        self._ctx.host._flush_effective_changes(previous)
        return True

    def delete_general(self, general_id: str) -> None:
        general = self._general(general_id)
        index = self._ctx.state.generals.index(general)
        previous_active_id = self._ctx.active_general_id
        self._ctx.state.generals.pop(index)
        if previous_active_id == general_id:
            self._ctx.active_general_id = None
        self._apply_active_general()
        removed_assignments = {
            control_id: assignment
            for control_id, assignment in self._ctx.state.midi_assignments.items()
            if control_id == midi_control_id("general", general_id)
        }
        try:
            self._ctx.host._save_generals()
        except Exception:
            self._ctx.state.midi_assignments.update(removed_assignments)
            self._ctx.state.generals.insert(index, general)
            self._ctx.active_general_id = previous_active_id
            self._apply_active_general()
            raise

    def release_piston(self) -> None:
        """Release an active piston at once (a recall follows) and tell its
        devices; a user's General stays."""
        if piston_name(self._ctx.active_general_id) is not None:
            self.release_general()

    def release_general(self) -> None:
        """Release the active General or piston without awaiting a device."""
        general_id = self._ctx.active_general_id
        if general_id is None:
            return
        self.set_general_active(general_id, False, confirmed=True)
        self._ctx.host._general_switched_off(general_id)

    def refresh_piston(self, previous: tuple[dict, ...]) -> None:
        """The instrument changed under an active piston: compute it again.
        ``previous`` is the effective state from before the change."""
        self._apply_active_general()
        self._ctx.host._flush_effective_changes(previous)

    def _general(self, general_id: str) -> RegisterGeneral:
        name = piston_name(general_id)
        if name is not None:
            return piston_registration(self._ctx.state, name)
        general = next(
            (item for item in self._ctx.state.generals if item.general_id == general_id),
            None,
        )
        if general is None:
            raise ValueError("General was not found")
        return general

    def _apply_active_general(self) -> None:
        self._ctx.host._registrations.apply()
        active = (
            self._general(self._ctx.active_general_id)
            if self._ctx.active_general_id is not None
            else None
        )
        for voice_id, voice in self._ctx.state.voices.items():
            voice.general_enabled = (
                active.voice_states.get(voice_id, False)
                if active is not None
                else None
            )
        for coupler in self._ctx.state.couplers:
            coupler.general_enabled = (
                active.coupler_states.get(
                    coupler.key, is_default_on_coupler(coupler.key)
                )
                if active is not None
                else None
            )
        for keyboard_id, tremolo in self._ctx.state.tremolos.items():
            tremolo.general_enabled = (
                active.tremolo_states.get(keyboard_id, False)
                # A piston leaves the tremolos to the hand.
                if active is not None and piston_name(active.general_id) is None
                else None
            )
        for key, register in self._ctx.state.aux.items():
            register.general_enabled = (
                active.aux_states.get(key, False)
                # ... and the section's switches.
                if active is not None and piston_name(active.general_id) is None
                else None
            )

    def _sync_general_routes(self) -> None:
        voice_ids = set(self._ctx.state.voices)
        coupler_keys = {coupler.key for coupler in self._ctx.state.couplers}
        keyboard_ids = [keyboard.object_id for keyboard in self._ctx.state.keyboards]
        for general in self._ctx.state.generals:
            general.voice_states = {
                voice_id: general.voice_states.get(voice_id, False)
                for voice_id in voice_ids
            }
            general.coupler_states = {
                key: general.coupler_states.get(key, is_default_on_coupler(key))
                for key in coupler_keys
            }
            general.tremolo_states = {
                keyboard_id: general.tremolo_states.get(keyboard_id, False)
                for keyboard_id in keyboard_ids
            }
            general.aux_states = {
                key: general.aux_states.get(key, False)
                for key in self._ctx.state.aux
            }
        self._apply_active_general()
