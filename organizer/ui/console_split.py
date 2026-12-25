"""Which half of the Console each window shows (Qt-free)."""

from __future__ import annotations


def split_console(keyboard_order: list[str], couplers: list) -> tuple[
    tuple[list[str], list], tuple[list[str], list]
]:
    """``(keyboard ids, couplers)`` for the main and the second window.

    The main window takes the first half of the keyboards, rounded down. An even
    count: couplers follow their destination keyboard. An odd count: all
    couplers go to the main window, which has fewer keyboards."""
    order = list(keyboard_order)
    half = len(order) // 2
    left, right = order[:half], order[half:]
    if len(order) % 2 or not order:
        return (left, list(couplers)), (right, [])
    return (
        (left, [c for c in couplers if c.destination_id in left]),
        (right, [c for c in couplers if c.destination_id in right]),
    )
