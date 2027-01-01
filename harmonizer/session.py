"""Key presses in, chords out: what the harmonizer remembers between notes."""
from harmonizer.engine import default_rules, harmonize
from harmonizer.table import Table
from harmonizer.types import Chord, Context, Key

HISTORY = 4


class Harmonizer:
    def __init__(self, key: Key, rules_factory=default_rules):
        self._rules_factory = rules_factory
        self.set_key(key)

    def set_key(self, key: Key) -> None:
        self._key = key
        self._table = Table.load(key.mode)
        self._rules = self._rules_factory(self._table)
        self.reset()

    def reset(self) -> None:
        self._history: tuple[Chord, ...] = ()
        self._held: set[int] = set()
        self._end_of_phrase = False

    def end_phrase(self) -> None:
        """The next note ends the phrase."""
        self._end_of_phrase = True

    def press(self, note: int) -> Chord:
        """The newest key is the melody."""
        context = Context(self._key, note, self._history, self._end_of_phrase)
        chord = harmonize(note, context, self._table, self._rules)
        self._end_of_phrase = False
        self._held.add(note)
        self._history = (self._history + (chord,))[-HISTORY:]
        return chord

    def release(self, note: int) -> bool:
        """True when the last held key went up: the accompaniment stops."""
        if note not in self._held:
            return False
        self._held.discard(note)
        return not self._held
