"""Split keyboard: bass voices play below the split key, discant from it up."""
from sound.protocol import DrawnState, KeyboardsChanged, NoteEvent

from tests.sound.test_core import make_core

KEYBOARDS = (("GO", 1, (1, 2, 3)),)
SPLIT = (("GO", 61, ((1, "bass"), (2, "discant"))),)


def _split_core(drawn=(1, 2, 3), splits=SPLIT):
    core, _factory = make_core(drawn=drawn)
    core.handle(KeyboardsChanged(KEYBOARDS, splits))
    return core


def _voices(core, note):
    return {voice_id for _kb, voice_id, sounding in core._sounding if sounding == note}


def test_bass_and_discant_voices_share_the_keyboard():
    core = _split_core()
    for note in (60, 61):
        core.handle(NoteEvent(1, note, True))
    assert _voices(core, 60) == {1, 3}
    assert _voices(core, 61) == {2, 3}
    for note in (60, 61):
        core.handle(NoteEvent(1, note, False))
    assert not core._sounding


def test_moving_the_split_while_a_key_is_held():
    core = _split_core()
    core.handle(NoteEvent(1, 60, True))
    core.handle(KeyboardsChanged(KEYBOARDS, (("GO", 60, SPLIT[0][2]),)))
    assert _voices(core, 60) == {2, 3}
    core.handle(KeyboardsChanged(KEYBOARDS))  # split off: every voice
    assert _voices(core, 60) == {1, 2, 3}
    core.handle(KeyboardsChanged(KEYBOARDS, SPLIT))
    assert _voices(core, 60) == {1, 3}
    core.handle(NoteEvent(1, 60, False))
    assert not core._sounding


def test_drawing_a_voice_respects_the_split():
    core = _split_core(drawn=(3,))
    core.handle(NoteEvent(1, 60, True))
    core.handle(DrawnState(frozenset({1, 2, 3})))
    assert _voices(core, 60) == {1, 3}


def test_without_a_split_every_voice_plays():
    core = _split_core(splits=())
    core.handle(NoteEvent(1, 60, True))
    assert _voices(core, 60) == {1, 2, 3}
