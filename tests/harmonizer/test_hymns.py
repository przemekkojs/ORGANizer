"""Whole tunes: the accompaniment must follow the melody, not only obey the rules."""
import pytest

from harmonizer.rules import NoDoubledSeventh
from harmonizer.session import Harmonizer
from harmonizer.table import Table
from harmonizer.types import Chord, Key
from tests.harmonizer.helpers import TABLE, ctx
from tools.dev.harmonize import parse_note

ODE = "E E F G G F E D C C D E E D D . E E F G G F E D C C D E D C . C"
SCALE_DOWN = "G F E D . C"
D_MINOR = ("D5 C5 Bb4 A4 G4 F4 E4 . D4 D4 E4 F4 G4 A4 Bb4 A4 G#4 . "
           "A4 A4 D5 C#5 D5 E5 F5 E5 D5 C#5 . D5")


def play(key, text, octave=4, shift=0):
    session, chords = Harmonizer(key), []
    for token in text.split():
        if token == ".":
            session.end_phrase()
            continue
        note = parse_note(token if token[-1].isdigit() else f"{token}{octave}")
        chords.append(session.press(note + shift))
    return chords


def foreign(key, chords):
    table = Table.load(key.mode)
    return [c for c in chords
            if c.function is None or key.degree(c.melody) not in table.get(c.function).tones]


def bass_part(key, chord):
    return Table.load(key.mode).get(chord.function).tones.index(key.degree(chord.bass))


def test_seventh_is_never_doubled():
    rule = NoDoubledSeventh(TABLE)
    assert not rule.check(ctx(None, 65), Chord("D7", 43, (53, 59, 62), 65))
    assert rule.check(ctx(None, 67), Chord("D7", 43, (53, 59, 62), 67))


def test_accompaniment_does_not_freeze():
    key = Key(2, "minor")
    chords = play(key, D_MINOR)
    assert chords[-1].function == "t"
    assert len(foreign(key, chords)) <= 1


@pytest.mark.parametrize("text", ["E D . C", SCALE_DOWN])
def test_cadence_onto_middle_c(text):
    key = Key(0, "major")
    last = play(key, text)[-1]
    assert last.function == "T" and key.degree(last.bass) == 0


def test_phrase_ends_on_the_root():
    key = Key(0, "major")
    assert key.degree(play(key, "E5 D5 . C5")[-1].bass) == 0


@pytest.mark.parametrize("tonic", range(12))
@pytest.mark.parametrize("octave", [4, 5])
def test_chords_follow_a_hymn(tonic, octave):
    key = Key(tonic, "major")
    chords = play(key, ODE, octave=octave, shift=tonic if tonic < 7 else tonic - 12)
    assert len(foreign(key, chords)) <= 1
    six_four = [c for c in chords if c.bass is not None and c.function and bass_part(key, c) == 2]
    assert len(six_four) <= len(chords) // 10
    assert chords[-1].function == "T"
