"""Shared UI label helpers."""

from organizer.models import OrganKeyboard


def coupler_label(
    source: OrganKeyboard, destination: OrganKeyboard, octave_shift: int,
    mode: str = "all",
) -> str:
    if mode != "all":
        letter = "B" if mode == "bass" else "M"
        if source.object_id == destination.object_id:
            return f"{source.name} {letter}"
        return f"{source.name}/{destination.name} {letter}"
    if source.object_id == destination.object_id:
        if octave_shift == -12:
            return f"{source.name}-Sub"
        if octave_shift == 12:
            return f"{source.name}-Super"
        return f"{source.name}/{destination.name}"
    label = f"{source.name}/{destination.name}"
    if octave_shift == -12:
        label += "-Sub"
    elif octave_shift == 12:
        label += "-Super"
    return label
