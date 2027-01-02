import pytest

from sound.spatial import (NEUTRAL_CUES, BusCues, Placement, bus_cues, default_height,
                           pipe_pan)


@pytest.mark.parametrize("note, pan", [
    (96, -0.01), (95, 0.01), (94, -0.02), (93, 0.02), (36, -0.31), (100, -0.01)])
def test_default_spread(note, pan):
    assert pipe_pan(note, 0, 0.0) == pytest.approx(pan)


def test_width_and_offset():
    assert pipe_pan(36, 100, 0.0) == -1.0  # 31 + 70, clamped
    assert pipe_pan(96, 100, 0.0) == pytest.approx(-0.71)
    assert pipe_pan(36, -50, 0.0) == pytest.approx(-0.155)
    assert pipe_pan(36, -100, 0.0) == 0.0
    assert pipe_pan(36, -100, 35.0) == pytest.approx(0.35)
    assert pipe_pan(36, -500, 0.0) == 0.0  # width is clamped


def test_centred_manual_is_neutral_in_level_and_tone():
    c = bus_cues(Placement())
    assert (c.gain, c.low_db, c.high_db, c.delay_ms, c.send, c.pan_offset) == (
        1.0, 0.0, 0.0, 5.5, 1.0, 0.0)


def test_pedal_default():
    assert default_height(True) == "bottom" and default_height(False) == "middle"
    c = bus_cues(Placement(height="bottom", pedal=True))
    assert c.gain == pytest.approx(10 ** (4 / 20))
    assert (c.low_db, c.high_db, c.delay_ms) == (5.0, -1.5, 4.0)


def test_far_top_right():
    c = bus_cues(Placement("right", "top", "far"))
    assert c.gain == pytest.approx(10 ** (-3 / 20))
    assert (c.high_db, c.delay_ms, c.send, c.pan_offset) == (-2.5, 11.0, 1.5, 35.0)


def test_neutral_cues_change_nothing():
    assert NEUTRAL_CUES == BusCues(1.0, 0.0, 0.0, 0.0, 1.0, 0.0)


def test_positiv_ignores_left_right_and_height():
    cues = bus_cues(Placement("left", "top", "positiv"))
    assert cues == bus_cues(Placement("right", "bottom", "positiv"))
    assert cues.delay_ms == 0
    assert cues.send == 0.45
    assert cues.high_db == 3.0
    assert cues.low_db == 0.0
    assert cues.pan_offset == 0.0
    assert cues.gain == pytest.approx(10 ** (2.0 / 20))
