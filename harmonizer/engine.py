"""The chord for one melody note."""
from dataclasses import dataclass

from harmonizer.preferences import Preference, default_preferences
from harmonizer.rules import HardRule, default_hard_rules, paired
from harmonizer.table import FunctionDef, Table
from harmonizer.types import Chord, Context
from harmonizer.voicing import voicings

RELAX_LEVELS = (0, 1, 2)
FIRST_FUNCTIONS = {"major": ("T", "D", "S"), "minor": ("t", "D", "s")}


@dataclass
class Rules:
    hard: list[HardRule]
    preferences: list[Preference]


def default_rules(table: Table) -> Rules:
    return Rules(default_hard_rules(table), default_preferences(table))


def harmonize(note: int, context: Context, table: Table, rules: Rules) -> Chord:
    functions = table.functions_for(context.key.degree(note))
    previous = context.previous
    chord = None
    if previous is None or previous.function is None:
        by_name = {f.name: f for f in functions}
        for name in FIRST_FUNCTIONS[context.key.mode]:
            if name in by_name:
                chord = _choose(context, [by_name[name]], rules)
                if chord:
                    break
    elif functions:
        if context.end_of_phrase:
            chord = _ending(context, functions, rules)
        chord = chord or _choose(context, functions, rules)
    return chord or _hold(previous, note)


def _ending(context: Context, functions, rules: Rules) -> Chord | None:
    by_name = {f.name: f for f in functions}
    for name in FIRST_FUNCTIONS[context.key.mode][:2]:      # tonic, else dominant
        if name in by_name:
            return _choose(context, [by_name[name]], rules)
    return None


def _choose(context: Context, functions: list[FunctionDef], rules: Rules) -> Chord | None:
    candidates = [(order, chord) for order, function in enumerate(functions)
                  for chord in voicings(context.key, function, context.melody)]
    for level in RELAX_LEVELS:
        hard = [r for r in rules.hard if r.relax_order is None or r.relax_order > level]
        passing = [(order, chord) for order, chord in candidates
                   if all(rule.check(context, chord) for rule in hard)]
        if passing:
            return _best(context, passing, rules.preferences)
    return None


def _best(context: Context, passing, preferences: list[Preference]) -> Chord:
    ranked = [(-_score(context, chord, preferences), order, _movement(context, chord),
               chord.voices, chord) for order, chord in passing]
    return min(ranked, key=lambda item: item[:4])[4]


def _score(context: Context, chord: Chord, preferences: list[Preference]) -> float:
    return sum(p.weight * p.score(context, chord) for p in preferences)


def _movement(context: Context, chord: Chord) -> int:
    if context.previous is None:
        return 0
    return sum(abs(b - a) for a, b, _ in paired(context.previous, chord))


def _hold(previous: Chord | None, note: int) -> Chord:
    """Keep the previous chord under the new note, without the voices it would cross."""
    if previous is None or previous.function is None:
        return Chord(None, None, (), note)
    bass = previous.bass if previous.bass is not None and previous.bass < note else None
    return Chord(previous.function, bass, tuple(n for n in previous.inner if n < note), note)
