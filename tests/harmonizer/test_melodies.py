import random
import time

import pytest

from harmonizer.rules import NoCrossing, NoParallels, SeventhResolves
from harmonizer.session import Harmonizer
from harmonizer.table import Table
from harmonizer.types import Context, Key

MELODIES = {
    "scale": [60, 62, 64, 65, 67, 69, 71, 72, 71, 69, 67, 65, 64, 62, 60],
    "leaps": [72, 79, 64, 77, 71, 60, 84, 72],
    "repeats": [67] * 12,
    "chromatic": [72, 73, 74, 75, 76, 78, 79, 80, 81, 82],
}


def play(key, notes):
    session = Harmonizer(key)
    return [session.press(note) for note in notes]


@pytest.mark.parametrize("mode", ["major", "minor"])
@pytest.mark.parametrize("name", MELODIES)
def test_no_hard_rule_is_broken(mode, name):
    table = Table.load(mode)
    rules = [NoCrossing(), NoParallels(), SeventhResolves(table)]
    for tonic in range(12):
        key = Key(tonic, mode)
        notes = [note + tonic for note in MELODIES[name]]
        chords = play(key, notes)
        assert chords == play(key, notes)
        for previous, chord in zip(chords, chords[1:]):
            context = Context(key, chord.melody, (previous,), False)
            for rule in rules:
                assert rule.check(context, chord), (key, type(rule).__name__, previous, chord)


def test_every_press_answers_fast():
    rng = random.Random(1)
    scale = [60, 62, 64, 65, 67, 69, 71, 72, 74, 76, 77, 79, 81]
    session = Harmonizer(Key(0, "major"))
    slowest = 0.0
    for _ in range(200):
        note = rng.choice(scale)
        start = time.perf_counter()
        session.press(note)
        slowest = max(slowest, time.perf_counter() - start)
    assert slowest < 0.05, f"slowest press {slowest * 1000:.0f} ms"
