"""The fixed pistons MP MF F FF TT RT: Generals computed from the instrument.

A piston sits where the active General does (``active_general_id``), so it
takes part in everything a General does without being stored anywhere.
Couplers: the pyramid and every keyboard's own unison; TT adds the octaves.
Tremolos are not part of a piston.
"""
from organizer.models.manual_order import pyramid_keys
from organizer.models.organ_objects import (
    OrganState,
    RegisterGeneral,
    Voice,
    midi_control_id,
    random_control_id,
)
from organizer.models.voice_types import VoiceType, footage_value

PISTONS = ("mp", "mf", "f", "ff", "tt", "rt")
_PREFIX = "piston:"


def piston_id(name: str) -> str:
    """The id that stands for the piston in ``active_general_id``."""
    if name not in PISTONS:
        raise ValueError(f"Unknown piston: {name}")
    return f"{_PREFIX}{name}"


def piston_name(general_id: str | None) -> str | None:
    """The piston an active-General id stands for, ``None`` for a General."""
    if general_id is None or not general_id.startswith(_PREFIX):
        return None
    return general_id[len(_PREFIX):]


def sostenuto_controls(state: OrganState) -> dict[str, str]:
    """Ordered {control_id: display name} of the keyboards' Sostenuto."""
    return {
        midi_control_id("sostenuto", keyboard.object_id): f"{keyboard.name}: Sostenuto"
        for keyboard in state.keyboards
    }


def playing_aid_controls() -> dict[str, str]:
    """Ordered {control_id: display name} of the pistons, the General Coupler
    and Random Voices."""
    controls = {
        midi_control_id("piston", name): f"Piston: {name.upper()}"
        for name in PISTONS
    }
    controls[midi_control_id("general-coupler")] = "General Coupler"
    controls[random_control_id()] = "Random voices"
    return controls


def _draws(name: str, voice: Voice, pedal: bool) -> bool:
    """Whether the piston draws the voice on a keyboard of that kind."""
    reed = voice.voice_type is VoiceType.REED
    mixture = voice.voice_type is VoiceType.MIXTURE
    if name == "rt":
        return reed
    if name == "mp":
        return (not reed and not mixture
                and footage_value(voice.footage) in ((16, 8) if pedal else (8,)))
    if name == "mf":
        return not voice.anches and not mixture
    if name == "f":
        return not mixture
    return True


def piston_registration(state: OrganState, name: str) -> RegisterGeneral:
    """What the piston gives for the instrument as it is now."""
    general_id = piston_id(name)
    drawn: set[int] = set()
    for keyboard in state.keyboards:
        pedal = keyboard.keyboard_type == "Pedal"
        for voice_id in keyboard.voice_ids or []:
            voice = state.voices.get(voice_id)
            if voice is not None and not voice.locked and _draws(name, voice, pedal):
                drawn.add(voice_id)
    pyramid = pyramid_keys(state.keyboards)
    return RegisterGeneral(
        general_id=general_id,
        name=name.upper(),
        voice_states={voice_id: voice_id in drawn for voice_id in state.voices},
        coupler_states={
            coupler.key: (
                coupler.key in pyramid
                or (coupler.mode == "all" and not coupler.octave_shift
                    and coupler.source_id == coupler.destination_id)
                or (name == "tt" and bool(coupler.octave_shift))
            )
            for coupler in state.couplers
        },
    )
