from harmonizer.rules import (NoCrossing, NoParallels, NotAllSameDirection, SeventhResolves,
                              ThirdNotDoubled, default_hard_rules)
from harmonizer.types import Chord
from tests.harmonizer.helpers import TABLE, ctx


def test_parallel_fifths_with_melody_rejected():
    prev = Chord("T", 48, (52, 55, 60), 67)
    assert not NoParallels().check(ctx(prev, 69), Chord("II", 50, (53, 57, 62), 69))


def test_contrary_motion_allowed():
    prev = Chord("T", 48, (55, 60, 64), 72)
    assert NoParallels().check(ctx(prev, 74), Chord("D", 43, (55, 59, 62), 74))


def test_d7_must_resolve():
    prev = Chord("D7", 43, (59, 62, 65), 67)
    rule = SeventhResolves(TABLE)
    assert rule.check(ctx(prev, 67), Chord("T", 48, (55, 60, 64), 67))
    assert not rule.check(ctx(prev, 67), Chord("S", 41, (57, 60, 65), 67))
    assert rule.check(ctx(prev, 67), Chord("D7", 47, (55, 62, 65), 67))


def test_d7_seventh_must_step_down():
    prev = Chord("D7", 43, (59, 62, 65), 67)
    assert not SeventhResolves(TABLE).check(ctx(prev, 72), Chord("T", 48, (60, 64, 67), 72))


def test_crossing_rejected():
    assert not NoCrossing().check(ctx(None, 60), Chord("T", 36, (55, 64), 60))


def test_doubled_third():
    rule = ThirdNotDoubled(TABLE)
    assert not rule.check(ctx(None, 76), Chord("T", 48, (55, 60, 64), 76))
    assert rule.check(ctx(None, 76), Chord("T", 48, (55, 60, 67), 76))


def test_all_voices_same_direction_rejected():
    prev = Chord("T", 48, (52, 55, 60), 64)
    rule = NotAllSameDirection()
    assert not rule.check(ctx(prev, 65), Chord("S", 53, (57, 60, 62), 65))
    assert rule.check(ctx(prev, 65), Chord("S", 41, (57, 60, 62), 65))


def test_no_previous_chord_passes():
    chord = Chord("T", 48, (64, 67, 72), 76)
    for rule in (NoParallels(), SeventhResolves(TABLE), NotAllSameDirection()):
        assert rule.check(ctx(None, 76), chord)


def test_relax_orders():
    assert [r.relax_order for r in default_hard_rules(TABLE)] == [None, None, None, None, 1, 2]
