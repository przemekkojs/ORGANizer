from types import SimpleNamespace

import pytest

from organizer.services.auto_volume import (
    MANUAL_NOTES, PEDAL_NOTES, TARGET_PEAK, chord, new_master,
)


def test_new_master():
    assert new_master(0.8, TARGET_PEAK) == pytest.approx(0.8)
    assert new_master(0.5, 2 * TARGET_PEAK) == pytest.approx(0.25)
    assert new_master(0.8, 0.01) == 1.0
    assert new_master(0.8, 0) is None
    assert new_master(0.8, 0.001) is None
    assert new_master(0.0, 0.5) is None


def test_chord_covers_the_pedal_and_every_manual():
    keyboards = [SimpleNamespace(channel=1, keyboard_type="Pedal"),
                 SimpleNamespace(channel=2, keyboard_type="Manual"),
                 SimpleNamespace(channel=3, keyboard_type="Manual")]
    assert chord(keyboards) == (
        [(1, n) for n in PEDAL_NOTES] + [(2, n) for n in MANUAL_NOTES]
        + [(3, n) for n in MANUAL_NOTES])


def test_a_shared_channel_is_not_pressed_twice():
    keyboard = SimpleNamespace(channel=1, keyboard_type="Manual")
    assert chord([keyboard, keyboard]) == [(1, n) for n in MANUAL_NOTES]
