from harmonizer.session import Harmonizer
from harmonizer.types import Key
from tests.harmonizer.helpers import C


def test_releasing_older_key_changes_nothing():
    session = Harmonizer(C)
    session.press(72)
    session.press(74)
    assert session.release(72) is False
    assert session.release(74) is True


def test_release_of_unknown_key():
    assert Harmonizer(C).release(72) is False


def test_history_survives_release():
    session = Harmonizer(C)
    first = session.press(76)
    session.release(76)
    assert session.press(76) != first


def test_set_key_forgets_everything():
    session = Harmonizer(C)
    first = session.press(76)
    session.end_phrase()
    session.set_key(C)
    assert session.release(76) is False
    assert session.press(76) == first


def test_other_key_takes_effect():
    session = Harmonizer(C)
    session.set_key(Key(9, "minor"))
    assert session.press(69).function == "t"


def test_end_phrase_acts_once():
    session = Harmonizer(C)
    session.press(74)
    session.end_phrase()
    assert session.press(72).function == "T"
    assert session._end_of_phrase is False


def test_same_key_pressed_twice():
    session = Harmonizer(C)
    session.press(72)
    session.press(72)
    assert session.release(72) is True
