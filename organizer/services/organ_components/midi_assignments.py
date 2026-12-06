"""MIDI control assignments: assign, validate, dispatch and enumerate controls."""
import copy
import json

from organizer.models import MidiControlAssignment, combination_controls, midi_control_id
from organizer.services.organ_components.context import OrganContext
from organizer.services.organ_components.helpers import (
    device_scopes_overlap,
    protocol_key_owner,
)


class MidiAssignmentManager:
    def __init__(self, ctx: OrganContext) -> None:
        self._ctx = ctx

    def set_midi_assignment(
        self,
        control_id: str,
        assignment: MidiControlAssignment | None,
    ) -> None:
        if control_id not in self.midi_control_ids():
            raise ValueError("Instrument control was not found")
        if assignment is not None:
            if (
                not isinstance(assignment.channel, int)
                or isinstance(assignment.channel, bool)
                or not 1 <= assignment.channel <= 16
                or not isinstance(assignment.note, int)
                or isinstance(assignment.note, bool)
                or not 0 <= assignment.note <= 127
            ):
                raise ValueError("Invalid MIDI control assignment")
            if assignment.device_ids is not None and (
                not assignment.device_ids
                or any(not isinstance(item, str) or not item for item in assignment.device_ids)
                or len(assignment.device_ids) != len(set(assignment.device_ids))
            ):
                raise ValueError("Invalid MIDI assignment device identifiers")

            if control_id.partition(":")[0] not in ("voice", "coupler"):
                owner = protocol_key_owner(
                    self._ctx.state, assignment.channel, assignment.note
                )
                if owner is not None:
                    raise ValueError(
                        f"MIDI note is reserved for {owner} on channel "
                        f"{assignment.channel}"
                    )
            valid_control_ids = self.midi_control_ids()
            for other_id, other in self._ctx.state.midi_assignments.items():
                if (
                    other_id != control_id
                    and other_id in valid_control_ids
                    and other.channel == assignment.channel
                    and other.note == assignment.note
                    and device_scopes_overlap(
                        other.device_ids, assignment.device_ids
                    )
                ):
                    raise ValueError(
                        "MIDI note is already assigned to another control"
                    )

        previous = self._ctx.state.midi_assignments.get(control_id)
        if assignment is None:
            self._ctx.state.midi_assignments.pop(control_id, None)
        else:
            self._ctx.state.midi_assignments[control_id] = copy.deepcopy(assignment)
        try:
            self._ctx.host.save()
            if self._ctx.active_profile_id is not None:
                self._ctx.host._persist_active_profile()
        except Exception:
            if previous is None:
                self._ctx.state.midi_assignments.pop(control_id, None)
            else:
                self._ctx.state.midi_assignments[control_id] = previous
            raise

    def has_midi_control(self, control_id: str) -> bool:
        return control_id in self.midi_control_ids()

    def set_midi_control_state(self, control_id: str, enabled: bool) -> bool:
        enabled = bool(enabled)
        for voice in self._ctx.state.voices.values():
            if control_id == midi_control_id("voice", voice.voice_id):
                return self._ctx.host.set_voice_enabled(voice.voice_id, enabled)

        for coupler in self._ctx.state.couplers:
            if control_id == midi_control_id("coupler", *coupler.key):
                previous = coupler.enabled
                if previous != enabled:
                    self._ctx.host.set_coupler(*coupler.key, enabled)
                return previous != enabled

        for general in self._ctx.state.generals:
            if control_id == midi_control_id("general", general.general_id):
                return self._ctx.host.set_general_active(general.general_id, enabled)

        controllers = [
            ("Crescendo", self._ctx.state.crescendo),
            *(("Swell", item) for item in self._ctx.state.swells),
            *(("General Swell", item) for item in self._ctx.state.general_swells),
        ]
        for kind, controller in controllers:
            if (
                controller is not None
                and control_id
                == midi_control_id("controller-active", kind, controller.object_id)
            ):
                if controller.active == enabled:
                    return False
                self._ctx.host.update_controller(kind, controller.object_id, active=enabled)
                return True

        for keyboard in self._ctx.state.keyboards:
            if control_id == midi_control_id("tremolo", keyboard.object_id):
                return self._ctx.host.set_tremolo_enabled(
                    keyboard.object_id, enabled
                )

        if control_id.startswith("canceler:"):
            _, _, rest = control_id.partition(":")
            kind, scope = json.loads(rest)
            previous = self._ctx.host.canceler_state(kind, scope)
            if previous != enabled:
                self._ctx.host.set_canceler(kind, scope, enabled)
            return previous != enabled

        raise ValueError("Instrument control was not found")

    def _prune_midi_assignments(self) -> None:
        valid = self.midi_control_ids()
        for control_id in list(self._ctx.state.midi_assignments):
            if control_id not in valid:
                del self._ctx.state.midi_assignments[control_id]

    def midi_control_ids(self) -> set[str]:
        control_ids = {
            midi_control_id("voice", voice_id)
            for voice_id in self._ctx.state.voices
        }
        control_ids.update(
            midi_control_id("coupler", *coupler.key)
            for coupler in self._ctx.state.couplers
        )
        control_ids.update(
            midi_control_id("general", general.general_id)
            for general in self._ctx.state.generals
        )
        control_ids.update(
            midi_control_id("controller-active", kind, controller.object_id)
            for kind, controller in (
                [("Crescendo", self._ctx.state.crescendo)]
                + [("Swell", item) for item in self._ctx.state.swells]
                + [("General Swell", item) for item in self._ctx.state.general_swells]
            )
            if controller is not None
        )
        control_ids.update(self._canceler_ids())
        control_ids.update(self._tremolo_ids())
        control_ids.update(combination_controls())
        return control_ids

    def _tremolo_ids(self) -> list[str]:
        return [
            midi_control_id("tremolo", keyboard.object_id)
            for keyboard in self._ctx.state.keyboards
        ]

    def _canceler_ids(self) -> list[str]:
        scopes = ["general", *(k.object_id for k in self._ctx.state.keyboards)]
        return [
            midi_control_id("canceler", kind, scope)
            for scope in scopes
            for kind in ("reed", "mixture", "anches", "fonds")
        ]

    def midi_control_states(self) -> dict[str, bool]:
        states = {
            midi_control_id("voice", voice_id): voice.enabled
            for voice_id, voice in self._ctx.state.voices.items()
        }
        states.update(
            (midi_control_id("coupler", *coupler.key), coupler.enabled)
            for coupler in self._ctx.state.couplers
        )
        states.update(
            (
                midi_control_id("general", general.general_id),
                general.general_id == self._ctx.active_general_id,
            )
            for general in self._ctx.state.generals
        )
        states.update(
            (
                midi_control_id("controller-active", kind, controller.object_id),
                controller.active,
            )
            for kind, controller in (
                [("Crescendo", self._ctx.state.crescendo)]
                + [("Swell", item) for item in self._ctx.state.swells]
                + [("General Swell", item) for item in self._ctx.state.general_swells]
            )
            if controller is not None
        )
        for control_id in self._canceler_ids():
            _, _, rest = control_id.partition(":")
            kind, scope = json.loads(rest)
            states[control_id] = self._ctx.host.canceler_state(kind, scope)
        for keyboard in self._ctx.state.keyboards:
            states[midi_control_id("tremolo", keyboard.object_id)] = (
                self._ctx.host.tremolo_enabled(keyboard.object_id)
            )
        return states
