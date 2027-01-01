import pytest

from harmonizer.table import Table
from harmonizer.types import Chord, Context, Key


def names(mode, degree):
    return [f.name for f in Table.load(mode).functions_for(degree)]


def test_major_rows():
    assert names("major", 0) == ["T", "S", "VI"]
    assert names("major", 5) == ["S", "II", "D7"]
    assert names("major", 6) == ["DD", "DD7"]
    assert names("major", 3) == []


def test_minor_rows():
    assert names("minor", 9) == ["S"]
    assert names("minor", 10) == ["III", "d"]
    assert names("minor", 4) == ["D/s", "D7/s"]


@pytest.mark.parametrize("mode", ["major", "minor"])
def test_every_listed_function_holds_its_note(mode):
    for degree in range(12):
        for function in Table.load(mode).functions_for(degree):
            assert degree in function.tones


def test_function_parts_and_targets():
    table = Table.load("major")
    d7 = table.get("D7")
    assert (d7.root, d7.third, d7.seventh) == (7, 11, 5)
    assert table.get("T").seventh is None
    assert d7.resolves_to == ("T", "VI")


def test_key_degree_and_validation():
    assert Key(9, "minor").degree(68) == 11
    with pytest.raises(ValueError):
        Key(0, "dorian")


def test_chord_and_context():
    chord = Chord("T", 48, (64, 67, 72), 76)
    assert chord.voices == (48, 64, 67, 72, 76)
    assert Chord(None, None, (), 60).voices == (60,)
    context = Context(Key(0, "major"), 74, (chord,), False)
    assert context.previous == chord and context.previous_melody == 76
    assert Context(Key(0, "major"), 74, (), False).previous is None
