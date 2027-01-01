"""Every way of laying a chord out under a melody note."""
from functools import lru_cache
from itertools import combinations

from harmonizer.table import FunctionDef
from harmonizer.types import Chord, Key

INNER_LOW = 48          # c
BASS_LOW, BASS_HIGH = 36, 60
INNER_GAP = 9           # the top inner voice is at most a major sixth below the melody
INNER_SPAN = 12


@lru_cache(maxsize=4096)
def voicings(key: Key, function: FunctionDef, melody: int,
             max_inner: int = 3) -> tuple[Chord, ...]:
    """Chords in a fixed order; with as many inner voices as there is room for."""
    pitches = [n for n in range(INNER_LOW, melody) if key.degree(n) in function.tones]
    required = {function.root, function.third}
    if function.seventh is not None:
        required = {function.third, function.seventh}
    for count in range(max_inner, -1, -1):
        found = []
        for inner in combinations(pitches, count):
            if inner and (melody - inner[-1] > INNER_GAP or inner[-1] - inner[0] > INNER_SPAN):
                continue
            ceiling = min(inner[0] if inner else melody, melody, BASS_HIGH + 1)
            basses = [n for n in range(BASS_LOW, ceiling) if key.degree(n) in function.tones]
            for bass in basses or [None]:
                chord = Chord(function.name, bass, inner, melody)
                sounding = {key.degree(n) for n in chord.voices}
                # completeness is waived only when there are too few voices for it
                if required <= sounding or len(chord.voices) <= len(required):
                    found.append(chord)
        if found:
            return tuple(found)
    return ()
