"""Judge a chord by whether the likely next melody notes can follow it."""
from harmonizer.preferences import Preference
from harmonizer.rules import HardRule
from harmonizer.table import Table
from harmonizer.types import Chord, Context, Key
from harmonizer.voicing import voicings

SCALES = {"major": (0, 2, 4, 5, 7, 9, 11), "minor": (0, 2, 3, 5, 7, 8, 10)}
LEADING = 11


def likely_next(key: Key, note: int) -> list[tuple[int, float]]:
    scale = SCALES[key.mode]
    around = [n for n in range(note - 12, note + 13) if key.degree(n) in scale]
    below = [n for n in reversed(around) if n < note]
    above = [n for n in around if n > note]
    if key.degree(note) == LEADING:
        return [(note + 1, 0.8), (note, 0.1), (below[0], 0.1)]
    return [(above[0], 0.3), (below[0], 0.3), (note, 0.2),
            (above[1], 0.07), (below[1], 0.07),
            (above[2], 0.015), (below[2], 0.015), (above[3], 0.015), (below[3], 0.015)]


class Lookahead(Preference):
    late = True         # costly: run on the best candidates only

    def __init__(self, table: Table, hard: list[HardRule], weight: float = 4.0):
        super().__init__(weight)
        self.table = table
        self.hard = hard

    def score(self, context, candidate):
        history = context.history + (candidate,)
        return sum(weight for note, weight in likely_next(context.key, candidate.melody)
                   if self._can_follow(Context(context.key, note, history, False)))

    def _can_follow(self, context: Context) -> bool:
        return any(
            all(rule.check(context, chord) for rule in self.hard)
            for function in self.table.functions_for(context.key.degree(context.melody))
            for chord in voicings(context.key, function, context.melody))
