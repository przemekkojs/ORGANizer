"""Which half of the Console each window shows."""
import pytest

from organizer.models import Coupler
from organizer.ui.console_split import split_console


def couplers_between(keyboards):
    return [Coupler(source, destination, 12) for destination in keyboards
            for source in keyboards]


@pytest.mark.parametrize("count, left_keyboards, right_keyboards, left_couplers", [
    (1, "", "a", "a"),
    (2, "a", "b", "a"),
    (3, "a", "bc", "abc"),
    (4, "ab", "cd", "ab"),
    (5, "ab", "cde", "abcde"),
    (6, "abc", "def", "abc"),
])
def test_split(count, left_keyboards, right_keyboards, left_couplers):
    order = list("abcdef"[:count])
    couplers = couplers_between(order)
    (left, left_c), (right, right_c) = split_console(order, couplers)
    assert left == list(left_keyboards)
    assert right == list(right_keyboards)
    assert left_c == [c for c in couplers if c.destination_id in left_couplers]
    assert right_c == [c for c in couplers if c.destination_id not in left_couplers]


def test_no_keyboards():
    assert split_console([], []) == (([], []), ([], []))
