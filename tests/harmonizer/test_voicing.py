import pytest

from harmonizer.table import Table
from harmonizer.types import Chord, Key
from harmonizer.voicing import voicings

C = Key(0, "major")
T = Table.load("major").get("T")
D7 = Table.load("major").get("D7")


def test_tonic_under_e5():
    result = voicings(C, T, 76)
    assert Chord("T", 48, (64, 67, 72), 76) in result
    for chord in result:
        assert len(chord.inner) == 3 and 36 <= chord.bass <= 60
        assert chord.bass < chord.inner[0] and chord.inner[0] >= 48 and chord.inner[-1] < 76
        assert {0, 4} <= {C.degree(n) for n in chord.voices}


def test_seventh_chord_keeps_third_and_seventh():
    result = voicings(C, D7, 67)
    assert result
    for chord in result:
        assert {11, 5} <= {C.degree(n) for n in chord.voices}


def test_low_melody_drops_voices():
    result = voicings(C, T, 52)
    assert result and all(len(c.inner) < 3 and max(c.voices) == 52 for c in result)


@pytest.mark.parametrize("melody", [36, 30])
def test_melody_at_or_below_bass_range(melody):
    result = voicings(C, T, melody)
    assert result and all(c.inner == () and c.bass is None for c in result)
