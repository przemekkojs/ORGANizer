"""Which manual is above which. The pedal is below every manual."""
from organizer.models.organ_objects import OrganKeyboard


def manual_order(keyboards: list[OrganKeyboard]) -> list[OrganKeyboard]:
    """Manuals only, lowest first: by ``manual_rank``, the unranked ones after
    the ranked ones in the order they were added."""
    return sorted(
        (item for item in keyboards if item.keyboard_type != "Pedal"),
        key=lambda item: (item.manual_rank is None, item.manual_rank or 0),
    )


def pyramid_keys(keyboards: list[OrganKeyboard]) -> set[tuple[str, str, int]]:
    """The General Coupler's couplers: every higher manual to every lower one
    and to the pedal, unison only. Keys are (source, destination, 0): the
    destination is the keyboard played."""
    low_to_high = [k for k in keyboards if k.keyboard_type == "Pedal"]
    low_to_high += manual_order(keyboards)
    return {
        (higher.object_id, lower.object_id, 0)
        for index, higher in enumerate(low_to_high)
        for lower in low_to_high[:index]
    }
