"""Display order of couplers (Qt-free). IDs and MIDI notes are unaffected."""

from organizer.models import Coupler

_SHIFT_ORDER = (0, 12, -12)


def ordered_coupler_groups(
    couplers: list[Coupler], keyboard_order: list[str]
) -> list[list[Coupler]]:
    """One group per destination keyboard, in ``keyboard_order``.

    Within a group: all unison couplers, then super (+12), then sub (-12), each
    by source in ``keyboard_order``; then each source's melody and bass couplers. Keyboards missing from the order follow in
    the order they first appear in ``couplers``."""
    order = list(keyboard_order)
    for coupler in couplers:
        for keyboard_id in (coupler.destination_id, coupler.source_id):
            if keyboard_id not in order:
                order.append(keyboard_id)
    rank = {keyboard_id: index for index, keyboard_id in enumerate(order)}
    groups: list[list[Coupler]] = []
    for destination_id in order:
        group = [c for c in couplers if c.destination_id == destination_id]
        if not group:
            continue
        group.sort(
            key=lambda c: (
                (
                    _SHIFT_ORDER.index(c.octave_shift)
                    if c.octave_shift in _SHIFT_ORDER
                    else len(_SHIFT_ORDER),
                    rank[c.source_id],
                )
                if c.mode == "all"
                # After the plain couplers, per source: melody, then bass.
                else (len(_SHIFT_ORDER) + 1, rank[c.source_id], c.mode == "bass")
            )
        )
        groups.append(group)
    return groups
