"""Preferences: how good an allowed chord is, 0..1, times a weight."""
from harmonizer.rules import paired
from harmonizer.table import Table
from harmonizer.types import Chord, Context


class Preference:
    late = False        # True: scored only for the best candidates

    def __init__(self, weight: float = 1.0):
        self.weight = weight

    def score(self, context: Context, candidate: Chord) -> float:
        raise NotImplementedError


class Change(Preference):
    """Every melody note should change something."""

    def __init__(self, table: Table, weight: float = 5.0):
        super().__init__(weight)

    def score(self, context, candidate):
        previous = context.previous
        if previous is None:
            return 0.0
        repeated = candidate.melody == previous.melody
        if candidate.function != previous.function:
            return 0.3 if repeated else 1.0
        if _degree(context, candidate.bass) != _degree(context, previous.bass):
            return 1.0 if repeated else 0.6
        if candidate.voices[:-1] != previous.voices[:-1]:
            return 0.6 if repeated else 0.3
        return 0.0


class ContraryBass(Preference):
    def __init__(self, weight: float = 2.0):
        super().__init__(weight)

    def score(self, context, candidate):
        previous = context.previous
        if previous is None or previous.bass is None or candidate.bass is None:
            return 0.0
        upper = sum(b - a for a, b, _ in paired(previous, candidate)[1:])
        return 1.0 if (candidate.bass - previous.bass) * upper < 0 else 0.0


class NotOnlyRoot(Preference):
    def __init__(self, table: Table, weight: float = 1.5):
        super().__init__(weight)
        self.table = table

    def score(self, context, candidate):
        if candidate.bass is None or candidate.function is None:
            return 0.0
        function = self.table.get(candidate.function)
        degree = context.key.degree(candidate.bass)
        if degree == function.root:
            return 0.7
        if degree != function.third:
            return 0.2
        previous = context.previous
        after_root = (previous is not None and previous.bass is not None
                      and previous.function is not None
                      and context.key.degree(previous.bass) == self.table.get(previous.function).root)
        return 1.0 if after_root else 0.5


class NoSixFour(Preference):
    """The fifth in the bass sounds unsettled: only when little else will do."""

    def __init__(self, table: Table, weight: float = 6.0):
        super().__init__(weight)
        self.table = table

    def score(self, context, candidate):
        if candidate.bass is None or candidate.function is None:
            return 1.0
        fifth = self.table.get(candidate.function).tones[2]
        return 0.0 if context.key.degree(candidate.bass) == fifth else 1.0


class SmallInnerMotion(Preference):
    def __init__(self, weight: float = 3.0):
        super().__init__(weight)

    def score(self, context, candidate):
        if context.previous is None:
            return 1.0
        moved = sum(abs(b - a) for a, b, inner in paired(context.previous, candidate) if inner)
        return 1.0 / (1.0 + moved / 4.0)


class UsualSuccession(Preference):
    def __init__(self, table: Table, weight: float = 4.0):
        super().__init__(weight)
        self.table = table

    def score(self, context, candidate):
        previous = context.previous
        if previous is None or previous.function is None or candidate.function is None:
            return 1.0
        before, after = previous.function, candidate.function
        if before in ("D", "D7") and after in ("S", "s", "II"):
            return 0.0
        targets = self.table.get(before).resolves_to
        if before.startswith(("DD", "D/")) and targets:
            same_family = after.replace("7", "") == before.replace("7", "")
            if not same_family and after not in targets:
                return 0.0
        return 1.0


class EndsWell(Preference):
    SCORES = {"T": 1.0, "t": 1.0, "D": 0.7, "S": 0.5, "s": 0.5, "VI": 0.4}

    def __init__(self, table: Table, weight: float = 1.0):
        super().__init__(weight)

    def score(self, context, candidate):
        return self.SCORES.get(candidate.function, 0.2)


class LeadingNoteNotDoubled(Preference):
    LEADING = 11

    def __init__(self, weight: float = 3.0):
        super().__init__(weight)

    def score(self, context, candidate):
        count = sum(context.key.degree(n) == self.LEADING for n in candidate.voices)
        return 0.0 if count > 1 else 1.0


def default_preferences(table: Table) -> list[Preference]:
    return [Change(table), ContraryBass(), NotOnlyRoot(table), NoSixFour(table), SmallInnerMotion(),
            UsualSuccession(table), EndsWell(table), LeadingNoteNotDoubled()]


def _degree(context: Context, note: int | None) -> int | None:
    return None if note is None else context.key.degree(note)
