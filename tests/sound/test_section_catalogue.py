from sound import section
from sound.protocol import (DrawnState, Feed, FullSync, KeyboardsChanged, SectionChanged,
                            SectionEntry, UnisonNote)


def _acc(key):
    return next(v for v in section.ACCESSORIES if v.key == key)


def test_fixed_voices_have_stable_ids_above_the_user_voices():
    assert section.FIXED_VOICE_BASE == 256
    assert [(v.voice_id, v.key) for v in section.STOPS] == [
        (256, "chamade16"), (257, "chamade8"), (258, "chamade4"), (259, "tuba8"), (260, "tuba4")]
    assert [(v.voice_id, v.key) for v in section.ACCESSORIES] == [
        (261, "zimbelstern"), (262, "orage"), (263, "glocken"), (264, "celesta"),
        (265, "xylophone"), (266, "grancassa"), (267, "bells")]
    assert [v.footage for v in section.STOPS] == ["16", "8", "4", "8", "4"]
    assert all(v.kind == "reed" for v in section.STOPS)
    assert section.fixed(257).name == "Chamade" and section.fixed(5) is None


def test_compasses_keyboards_and_kinds():
    assert (_acc("glocken").low, _acc("glocken").high) == (48, 84)
    assert (_acc("celesta").low, _acc("celesta").high) == (36, 96)
    assert (_acc("xylophone").low, _acc("xylophone").high) == (48, 84)
    bells = _acc("bells")
    assert section.feed_range(bells, pedal=False) == (48, 79, 0)
    assert section.feed_range(bells, pedal=True) == (36, 67, 12)
    cassa = _acc("grancassa")
    assert (cassa.manuals, cassa.pedal, cassa.fold) == (False, True, 36)
    assert section.feed_range(cassa, pedal=True) == (36, 47, 0)
    orage = _acc("orage")
    assert (orage.manuals, orage.pedal, orage.drone_notes, orage.footage) == (
        False, True, (36, 37, 38), "16")
    assert [_acc(k).footage for k in ("glocken", "celesta", "xylophone", "bells")] == [
        "4", "4", "4", "8"]
    assert {v.key: v.kind for v in section.ACCESSORIES} == {
        "zimbelstern": "drone", "orage": "drone", "glocken": "struck", "celesta": "damped",
        "xylophone": "struck", "grancassa": "struck", "bells": "struck"}


def test_section_messages():
    feed = Feed(2)
    assert (feed.low, feed.high, feed.shift) == (0, 127, 0)
    entry = SectionEntry(257, (feed,))
    assert SectionChanged((entry,)).entries == (entry,)
    assert UnisonNote(1, 60, True).on
    assert FullSync((), KeyboardsChanged(()), DrawnState(frozenset())).section == ()
