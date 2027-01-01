import pytest

from harmonizer.engine import default_rules, harmonize
from harmonizer.types import Chord, Context
from tests.harmonizer.helpers import C, TABLE


def run(notes, key=C, end_at=None):
    history = ()
    for index, note in enumerate(notes):
        context = Context(key, note, history, index == end_at)
        history += (harmonize(note, context, TABLE, default_rules(TABLE)),)
    return list(history)


def after(previous, note):
    return harmonize(note, Context(C, note, (previous,), False), TABLE, default_rules(TABLE))


def test_first_chord_is_tonic():
    assert run([76])[0].function == "T"


def test_first_note_outside_main_functions_sounds_alone():
    assert run([66])[0] == Chord(None, None, (), 66)


def test_every_note_changes_something():
    chords = run([76, 74, 72, 72])
    assert all(a.voices[:-1] != b.voices[:-1] for a, b in zip(chords, chords[1:]))


def test_note_without_function_holds_chord():
    first, second = run([76, 75])
    assert (second.function, second.bass, second.inner) == (first.function, first.bass, first.inner)


def test_end_of_phrase_forces_tonic_or_dominant():
    assert run([74, 72], end_at=1)[-1].function == "T"
    assert run([76, 74], end_at=1)[-1].function == "D"


def test_impossible_resolution_holds_d7():
    got = after(Chord("D7", 43, (59, 62, 65), 67), 80)
    assert got.melody == 80
    assert got.function == "D7"          # G sharp only offers E chords: hold


def test_hold_removes_crossing_voices():
    got = after(Chord("D7", 43, (59, 62, 65), 67), 61)
    assert got.voices == (43, 59, 61)


@pytest.mark.parametrize("note", [36, 30])
def test_very_low_melody(note):
    assert run([note])[0].voices == (note,)


def test_deterministic():
    assert run([72, 74, 76, 77, 79, 72]) == run([72, 74, 76, 77, 79, 72])
