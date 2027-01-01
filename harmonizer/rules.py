"""Hard rules: a candidate chord is allowed or not."""
from harmonizer.table import Table
from harmonizer.types import Chord, Context


def paired(previous: Chord, candidate: Chord) -> list[tuple[int, int, bool]]:
    """(from, to, is_inner) per voice: bass, inner voices from the top, melody."""
    pairs = []
    if previous.bass is not None and candidate.bass is not None:
        pairs.append((previous.bass, candidate.bass, False))
    pairs += [(a, b, True) for a, b in zip(reversed(previous.inner), reversed(candidate.inner))]
    pairs.append((previous.melody, candidate.melody, False))
    return pairs


class HardRule:
    relax_order: int | None = None      # None: never relaxed

    def check(self, context: Context, candidate: Chord) -> bool:
        raise NotImplementedError


class NoCrossing(HardRule):
    def check(self, context, candidate):
        return all(note < candidate.melody for note in candidate.voices[:-1])


class NoParallels(HardRule):
    def check(self, context, candidate):
        if context.previous is None:
            return True
        pairs = paired(context.previous, candidate)
        for i, (a, b, _) in enumerate(pairs):
            for c, d, _ in pairs[i + 1:]:
                if (b - a) * (d - c) <= 0:
                    continue
                before, after = abs(a - c) % 12, abs(b - d) % 12
                if before == after and before in (0, 7):
                    return False
        return True


class SeventhResolves(HardRule):
    def __init__(self, table: Table):
        self.table = table

    def check(self, context, candidate):
        previous = context.previous
        if previous is None or previous.function is None:
            return True
        left = self.table.get(previous.function)
        if left.seventh is None or candidate.function == previous.function:
            return True
        if candidate.function not in left.resolves_to:
            return False
        fifth = self.table.get(candidate.function).tones[2]
        for old, new, inner in paired(previous, candidate):
            degree = context.key.degree(old)
            if degree == left.seventh and old - new not in (1, 2):
                return False
            if degree == left.third and new - old != 1:
                if not (inner and new < old and context.key.degree(new) == fifth):
                    return False
        return True


class NoDoubledSeventh(HardRule):
    """Two voices on the seventh cannot both step down without parallel octaves."""

    def __init__(self, table: Table):
        self.table = table

    def check(self, context, candidate):
        if candidate.function is None:
            return True
        seventh = self.table.get(candidate.function).seventh
        return seventh is None or sum(
            context.key.degree(n) == seventh for n in candidate.voices) <= 1


class ThirdNotDoubled(HardRule):
    relax_order = 1

    def __init__(self, table: Table):
        self.table = table

    def check(self, context, candidate):
        if candidate.function is None:
            return True
        third = self.table.get(candidate.function).third
        return sum(context.key.degree(n) == third for n in candidate.voices) <= 1


class NotAllSameDirection(HardRule):
    relax_order = 2

    def check(self, context, candidate):
        if context.previous is None:
            return True
        moves = [b - a for a, b, _ in paired(context.previous, candidate)]
        if len(moves) < 2:
            return True
        return not (all(m > 0 for m in moves) or all(m < 0 for m in moves))


def default_hard_rules(table: Table) -> list[HardRule]:
    return [NoCrossing(), NoParallels(), SeventhResolves(table), NoDoubledSeventh(table),
            ThirdNotDoubled(table), NotAllSameDirection()]
