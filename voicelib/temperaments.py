"""The exact built-in temperament table (standard library only).

Offsets are cents from equal temperament for pitch classes C..B, relative to A.
"""
import math

_PURE_FIFTH = 1200 * math.log2(3 / 2)
_PYTHAGOREAN_COMMA = 1200 * math.log2(3**12 / 2**19)
_SYNTONIC_COMMA = 1200 * math.log2(81 / 80)


def _offsets(first: int, narrowed, amount: float) -> tuple[float, ...]:
    """Tune 12 notes along the fifths, starting `first` fifths from C.

    `narrowed` numbers the fifths by the same count of their lower note
    (C-G is 0, F-C is -1); each of them is `amount` cents smaller than pure.
    """
    def fifth(step):
        return _PURE_FIFTH - (amount if step in narrowed else 0.0)

    offsets = [0.0] * 12
    for position in range(first, first + 12):
        cents = (sum(map(fifth, range(0, position)))
                 - sum(map(fifth, range(position, 0))))
        pitch_class = 7 * position % 12
        offsets[pitch_class] = (cents - 100 * pitch_class + 600) % 1200 - 600
    return tuple(offset - offsets[9] for offset in offsets)


TEMPERAMENTS: dict[str, tuple[float, ...]] = {
    "equal": (0.0,) * 12,
    # C-G, G-D, D-A, B-F#
    "werckmeister3": _offsets(-3, {0, 1, 2, 5}, _PYTHAGOREAN_COMMA / 4),
    # C-G-D-A-E; Db..F# puts the leftover schisma on F#-C#
    "kirnberger3": _offsets(-5, range(0, 4), _SYNTONIC_COMMA / 4),
    # F-C-G-D-A-E-B
    "vallotti": _offsets(-3, range(-1, 5), _PYTHAGOREAN_COMMA / 6),
    # Eb..G#
    "meantone4": _offsets(-3, range(-3, 8), _SYNTONIC_COMMA / 4),
}
