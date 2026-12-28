"""Which manual is above which. The pedal is below every manual."""
from organizer.models.organ_objects import OrganKeyboard


def manual_order(keyboards: list[OrganKeyboard]) -> list[OrganKeyboard]:
    """Manuals only, lowest first: by ``manual_rank``, the unranked ones after
    the ranked ones in the order they were added."""
    return sorted(
        (item for item in keyboards if item.keyboard_type != "Pedal"),
        key=lambda item: (item.manual_rank is None, item.manual_rank or 0),
    )
