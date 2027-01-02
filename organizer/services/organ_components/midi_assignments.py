"""MIDI control assignments: assign, validate, dispatch and enumerate controls."""
import copy
import json

from midi.switches import (
    DATA_LSB_CC,
    DATA_MSB_CC,
    DEFAULT_TYPE,
    NRPN_LSB_CC,
    NRPN_MSB_CC,
)
from organizer.models.harmonizer_settings import harmonizer_controls
from organizer.models import (
    PISTONS,
    playing_aid_controls,
    sostenuto_controls,
    MidiControlAssignment,
    combination_controls,
    divisional_controls,
    registration_controls,
    is_assigned,
    midi_control_id,
)
from organizer.services.organ_components.context import OrganContext
from organizer.services.organ_components.helpers import (
    device_scopes_overlap,
    protocol_key_owner,
)


_NOTE_INPUT_TYPES = ("momentary-note", "alternating-note")
# The CCs that make up an NRPN message.
_NRPN_CCS = (NRPN_MSB_CC, NRPN_LSB_CC, DATA_MSB_CC, DATA_LSB_CC)


def _input_key(assignment: MidiControlAssignment) -> tuple:
    """(message family, ...) of the device message an assignment listens to."""
    kind = assignment.type
    if kind == DEFAULT_TYPE:
        return ("note", assignment.channel, assignment.note)
    if kind == "momentary-sysex":
        return ("sysex", assignment.sysex)
    family = "program" if kind.endswith("program") else kind.rpartition("-")[2]
    return (family, assignment.input_channel, assignment.number)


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
            assignment.validate()
            if assignment.device_ids is not None and (
                not assignment.device_ids
                or any(not isinstance(item, str) or not item for item in assignment.device_ids)
                or len(assignment.device_ids) != len(set(assignment.device_ids))
            ):
                raise ValueError("Invalid MIDI assignment device identifiers")

            self._check_protocol_keys(control_id, assignment)
            self._check_pedal_ccs(assignment)
            self._check_collisions(control_id, assignment)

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

    def _check_protocol_keys(
        self, control_id: str, assignment: MidiControlAssignment
    ) -> None:
        if control_id.partition(":")[0] in ("voice", "coupler"):
            return
        keys = []
        if assignment.has_host_note:
            keys.append((assignment.channel, assignment.note))
        if assignment.type in _NOTE_INPUT_TYPES:
            keys.append((assignment.input_channel, assignment.number))
        for channel, note in keys:
            owner = protocol_key_owner(self._ctx.state, channel, note)
            if owner is not None:
                raise ValueError(
                    f"MIDI note is reserved for {owner} on channel {channel}"
                )

    def _check_pedal_ccs(self, assignment: MidiControlAssignment) -> None:
        """A switch may not read the CCs a pedal of the same device sends."""
        family = _input_key(assignment)[0]
        if family not in ("cc", "nrpn"):
            return
        state = self._ctx.state
        for pedal in (state.crescendo, *state.swells, *state.general_swells):
            if pedal is None or not is_assigned(pedal.device_id):
                continue
            taken = (
                pedal.cc == assignment.number
                if family == "cc"
                else pedal.cc in _NRPN_CCS
            )
            if taken and device_scopes_overlap(
                [pedal.device_id], assignment.device_ids
            ):
                raise ValueError(f"MIDI CC {pedal.cc} is used by {pedal.name}")

    def _check_collisions(
        self, control_id: str, assignment: MidiControlAssignment
    ) -> None:
        valid_control_ids = self.midi_control_ids()
        for other_id, other in self._ctx.state.midi_assignments.items():
            if (
                other_id == control_id
                or other_id not in valid_control_ids
                or not device_scopes_overlap(other.device_ids, assignment.device_ids)
            ):
                continue
            same_input = _input_key(other) == _input_key(assignment)
            same_host_note = (
                assignment.has_host_note
                and (other.channel, other.note)
                == (assignment.channel, assignment.note)
            )
            if same_input or same_host_note:
                what = (
                    "note"
                    if same_host_note or _input_key(assignment)[0] == "note"
                    else "message"
                )
                raise ValueError(f"MIDI {what} is already assigned to another control")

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
                    self._ctx.host.set_coupler(*coupler.route, enabled, coupler.mode)
                return previous != enabled

        for general in self._ctx.state.generals:
            if control_id == midi_control_id("general", general.general_id):
                return self._ctx.host.set_general_active(general.general_id, enabled)

        for name in PISTONS:
            if control_id == midi_control_id("piston", name):
                return self._ctx.host.set_piston(name, enabled)
        if control_id == midi_control_id("general-coupler"):
            previous = self._ctx.host.general_coupler_on
            if previous != enabled:
                self._ctx.host.set_general_coupler(enabled)
            return previous != enabled

        for keyboard in self._ctx.state.keyboards:
            if control_id == midi_control_id("sostenuto", keyboard.object_id):
                previous = keyboard.sostenuto_on
                if previous != enabled:
                    self._ctx.host.set_sostenuto(keyboard.object_id, enabled)
                return previous != enabled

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

        for key in self._ctx.state.aux:
            if control_id == midi_control_id("aux", key):
                return self._ctx.host.set_aux_enabled(key, enabled)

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
        control_ids.update(
            midi_control_id("aux", key) for key in self._ctx.state.aux)
        control_ids.update(combination_controls())
        control_ids.update(playing_aid_controls())
        control_ids.update(divisional_controls(self._ctx.state))
        control_ids.update(registration_controls(self._ctx.state))
        control_ids.update(harmonizer_controls())
        control_ids.update(sostenuto_controls(self._ctx.state))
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
            for kind in ("reed", "mixture", "anches", "fonds", "couplers", "octaves")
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
        states.update(
            (midi_control_id("piston", name), self._ctx.host.active_piston == name)
            for name in PISTONS
        )
        states[midi_control_id("general-coupler")] = self._ctx.host.general_coupler_on
        states.update(
            (midi_control_id("sostenuto", keyboard.object_id), keyboard.sostenuto_on)
            for keyboard in self._ctx.state.keyboards
        )
        for control_id in self._canceler_ids():
            _, _, rest = control_id.partition(":")
            kind, scope = json.loads(rest)
            states[control_id] = self._ctx.host.canceler_state(kind, scope)
        for keyboard in self._ctx.state.keyboards:
            states[midi_control_id("tremolo", keyboard.object_id)] = (
                self._ctx.host.tremolo_enabled(keyboard.object_id)
            )
        states.update(
            (midi_control_id("aux", key), register.enabled)
            for key, register in self._ctx.state.aux.items()
        )
        return states
