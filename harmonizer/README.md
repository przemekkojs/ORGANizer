# harmonizer

Live accompaniment for a melody: a key and a note in, a five-voice chord out.
Standard library only; imports no other package of the application. The app plays
it live from the Harmonizer tab (`organizer/services/accompaniment.py`). Design:
`docs/superpowers/specs/2027-01-01-harmonizer-algorithm-design.md`.

```python
from harmonizer.session import Harmonizer
from harmonizer.types import Key

session = Harmonizer(Key(0, "major"))   # tonic 0 = C
chord = session.press(76)               # Chord(function, bass, inner, melody)
session.end_phrase()                    # the next note ends the phrase
session.release(76)                     # True: stop the accompaniment
```

`Chord.bass` is separate from `Chord.inner`, so the caller may send it to the pedal.

- `tables/major.json`, `tables/minor.json`: which functions fit each degree, and
  where dominants resolve. A new scale is a new table plus its mode in
  `types.MODES`, `engine.FIRST_FUNCTIONS` and `lookahead.SCALES`.
- `rules.py`: hard rules, `check(context, candidate) -> bool`. `relax_order`
  set: may be dropped when nothing passes, lowest first.
- `preferences.py`, `lookahead.py`: `score(context, candidate)` in 0..1 times a
  weight. Add or remove rules in `engine.default_rules`, or pass a
  `rules_factory` to `Harmonizer`.

Listen to it: `python -m tools.dev.harmonize --key C --notes "E5 D5 C5" --midi out.mid`.
