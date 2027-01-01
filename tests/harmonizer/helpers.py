from harmonizer.table import Table
from harmonizer.types import Context, Key

C = Key(0, "major")
TABLE = Table.load("major")


def ctx(previous, melody, end_of_phrase=False, key=C):
    return Context(key, melody, () if previous is None else (previous,), end_of_phrase)
