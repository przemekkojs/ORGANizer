from harmonizer.preferences import (Change, ContraryBass, EndsWell, LeadingNoteNotDoubled,
                                    NoSixFour, NotOnlyRoot, SmallInnerMotion, UsualSuccession,
                                    default_preferences)
from harmonizer.types import Chord
from tests.harmonizer.helpers import TABLE, ctx

PREV = Chord("T", 48, (64, 67, 72), 76)


def better(rule, context, good, bad):
    assert rule.score(context, good) > rule.score(context, bad)


def test_repeated_note_prefers_new_bass_over_new_function():
    better(Change(TABLE), ctx(PREV, 76),
           Chord("T", 52, (60, 67, 72), 76), Chord("VI", 45, (64, 69, 72), 76))


def test_new_note_prefers_new_function():
    better(Change(TABLE), ctx(PREV, 74),
           Chord("D", 43, (62, 67, 71), 74), Chord("T", 52, (60, 67, 72), 74))


def test_contrary_bass():
    better(ContraryBass(), ctx(PREV, 77),
           Chord("S", 41, (65, 69, 72), 77), Chord("S", 53, (65, 69, 72), 77))


def test_not_only_root():
    better(NotOnlyRoot(TABLE), ctx(PREV, 76),
           Chord("T", 52, (60, 67, 72), 76), Chord("T", 55, (60, 64, 72), 76))


def test_six_four_is_avoided():
    better(NoSixFour(TABLE), ctx(PREV, 76),
           Chord("T", 52, (60, 67, 72), 76), Chord("T", 55, (60, 64, 72), 76))


def test_small_inner_motion():
    better(SmallInnerMotion(), ctx(PREV, 76),
           Chord("T", 52, (64, 67, 72), 76), Chord("T", 52, (55, 60, 64), 76))


def test_no_subdominant_after_dominant():
    context = ctx(Chord("D", 43, (59, 62, 67), 74), 72)
    assert UsualSuccession(TABLE).score(context, Chord("S", 41, (57, 60, 65), 72)) == 0
    assert UsualSuccession(TABLE).score(context, Chord("T", 48, (55, 64, 67), 72)) == 1


def test_secondary_dominant_goes_to_its_target():
    context = ctx(Chord("DD", 50, (57, 62, 69), 78), 79)
    rule = UsualSuccession(TABLE)
    assert rule.score(context, Chord("T", 48, (64, 67, 72), 79)) == 0
    assert rule.score(context, Chord("D", 43, (62, 67, 71), 79)) == 1


def test_ends_well():
    better(EndsWell(TABLE), ctx(PREV, 76),
           Chord("T", 48, (64, 67, 72), 76), Chord("III", 40, (67, 71, 74), 76))


def test_leading_note_not_doubled():
    better(LeadingNoteNotDoubled(), ctx(PREV, 83),
           Chord("D", 43, (74, 77, 79), 83), Chord("D", 43, (71, 74, 79), 83))


def test_defaults():
    assert len(default_preferences(TABLE)) == 8
