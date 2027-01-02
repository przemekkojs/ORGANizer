"""Key mapping of the historical keyboard options (midi.keyboard_options)."""
import pytest

from midi.keyboard_options import KeyOptions, map_key


def test_defaults_change_nothing():
    assert [map_key(KeyOptions(), n) for n in range(128)] == list(range(128))


def test_short_octave():
    options = KeyOptions(short_octave=True)
    expected = {40: 36, 41: 41, 42: 38, 43: 43, 44: 40}
    for note in range(128):
        wanted = note if note >= 45 else expected.get(note)
        assert map_key(options, note) == wanted


def test_no_cis():
    options = KeyOptions(no_cis=True)
    assert map_key(options, 37) is None
    assert map_key(options, 36) == 36 and map_key(options, 49) == 49


def test_inverted_range():
    options = KeyOptions(low=36, high=96, inverted=True)
    assert map_key(options, 36) == 96
    assert map_key(options, 96) == 36
    assert map_key(options, 35) is None and map_key(options, 97) is None


@pytest.mark.parametrize("options, silent, plays", [
    (KeyOptions(low=40), 39, 40),
    (KeyOptions(high=90), 91, 90),
])
def test_one_sided_range(options, silent, plays):
    assert map_key(options, silent) is None
    assert map_key(options, plays) == plays
