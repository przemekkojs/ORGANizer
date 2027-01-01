# Harmonizer Algorithm (version 1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A library that takes a key and a melody, note by note, and returns the five-voice chord for each note.

**Architecture:** A new top-level package `harmonizer`: the note-to-function tables are JSON data, voicings are generated, hard rules filter them, preferences score them, and a small stateful session handles key presses. No MIDI driver, no UI and no edition wiring: those get their own spec.

**Tech Stack:** Python 3.11+, standard library only, pytest.

**Spec:** `docs/superpowers/specs/2027-01-01-harmonizer-algorithm-design.md`

## Global Constraints

- `harmonizer` imports nothing from `organizer`, `midi`, `sound`, `voicelib`, Qt or numpy.
- Same key, same melody, same starting state: same chords. No randomness, no iteration over sets where order affects the result.
- Notes are MIDI numbers (`int`). Inner voices are at least 48; the bass is 36..60 and below every inner voice; no added voice reaches or passes the melody.
- `harmonizer` is not added to `tools/stage.py`, so no package ships it yet.
- Tests live in `tests/harmonizer/` (with `__init__.py`). Every pytest run: `python -m pytest <targets> -q > build/test.log 2>&1` in the background (delete the old log first) and `python -m tools.dev.test_progress`.
- Work on branch `feature/harmonizer`. Stage only the named files; never `git commit -a`.

## Review Focus

- Overlapping keys: releasing an older key while a newer one is held changes nothing (Task 7).
- Key change or reset while a key is held: no stale chord or history survives (Task 7).
- Melody at or below the bass range (for example 36 or 30): the melody sounds alone or with fewer voices, no exception (Tasks 2, 5).
- A leap right after D7, so no resolution is possible: the previous chord is held minus crossing voices (Task 5).
- A long hymn: every press answers in under 50 ms (Task 8).

---

### Task 1: Types and function tables

**Files:**
- Create: `harmonizer/__init__.py`, `harmonizer/types.py`, `harmonizer/table.py`, `harmonizer/tables/major.json`, `harmonizer/tables/minor.json`
- Test: `tests/harmonizer/test_table.py`

**Interfaces (Produces):**
- `types.Key(tonic: int, mode: str)`, frozen; tonic 0..11 (C = 0), mode `"major"` or `"minor"`, else `ValueError`; `degree(note) -> int` = `(note - tonic) % 12`.
- `types.Chord(function: str | None, bass: int | None, inner: tuple[int, ...], melody: int)`, frozen; `inner` ascending; `voices -> tuple[int, ...]` from bass to melody.
- `types.Context(key: Key, melody: int, history: tuple[Chord, ...], end_of_phrase: bool)`; properties `previous -> Chord | None`, `previous_melody -> int | None`.
- `table.FunctionDef(name, tones: tuple[int, ...], resolves_to: tuple[str, ...])`: `tones` are degrees in the order root, third, fifth, [seventh]. `root`, `third`, `seventh -> int | None`.
- `table.Table.load(mode) -> Table`; `functions_for(degree) -> tuple[FunctionDef, ...]` in spec order; `get(name) -> FunctionDef`.

Table content (degrees):

| major | tones | minor | tones |
|---|---|---|---|
| T | 0 4 7 | t | 0 3 7 |
| S | 5 9 0 | s | 5 8 0 |
| D | 7 11 2 | D | 7 11 2 |
| D7 | 7 11 2 5 | D7 | 7 11 2 5 |
| II | 2 5 9 | II | 2 5 8 |
| III | 4 7 11 | III | 3 7 10 |
| VI | 9 0 4 | VI | 8 0 3 |
| DD | 2 6 9 | S | 5 9 0 |
| DD7 | 2 6 9 0 | d | 7 10 2 |
| D/VI | 4 8 11 | D/s | 0 4 7 |
| D7/VI | 4 8 11 2 | D7/s | 0 4 7 10 |
| | | DD | 2 6 9 |
| | | DD7 | 2 6 9 0 |

Note rows are the spec's two tables (`C sharp` in A minor is degree 4, `F sharp` is degree 9 and lists only `S`). They are stored explicitly in the JSON, not derived from `tones`.

`resolves_to`: D7 → T, VI (minor: t, VI); DD7 → D, D7; D7/VI → VI; D7/s → s. The triads DD, D/VI, D/s carry the same targets as their sevenths (used by a preference only). Others empty.

- [ ] **Step 1: Write the failing tests**

```python
def names(mode, degree):
    return [f.name for f in Table.load(mode).functions_for(degree)]

def test_major_rows():
    assert names("major", 0) == ["T", "S", "VI"]
    assert names("major", 5) == ["S", "II", "D7"]
    assert names("major", 6) == ["DD", "DD7"]
    assert names("major", 3) == []

def test_minor_rows():
    assert names("minor", 9) == ["S"]
    assert names("minor", 10) == ["III", "d"]
    assert names("minor", 4) == ["D/s", "D7/s"]

@pytest.mark.parametrize("mode", ["major", "minor"])
def test_every_listed_function_holds_its_note(mode):
    for degree in range(12):
        for f in Table.load(mode).functions_for(degree):
            assert degree in f.tones

def test_key_degree_and_validation():
    assert Key(9, "minor").degree(68) == 11
    with pytest.raises(ValueError):
        Key(0, "dorian")
```

- [ ] **Step 2:** Run `tests/harmonizer`; expected: import error.
- [ ] **Step 3:** Implement the types and `Table`.
- [ ] **Step 4:** Run `tests/harmonizer`; expected: PASS.
- [ ] **Step 5:** Commit `feat(harmonizer): types and function tables`.

---

### Task 2: Voicings

**Files:**
- Create: `harmonizer/voicing.py`
- Test: `tests/harmonizer/test_voicing.py`

**Interfaces:**
- Consumes: Task 1.
- Produces: `voicings(key: Key, function: FunctionDef, melody: int) -> list[Chord]`, deterministic order.

Rules of generation (call):
- inner: three distinct pitches of chord tones, each ≥ 48 and < melody, highest no more than 9 semitones below the melody, lowest to highest ≤ 12;
- bass: any chord tone, 36..60, below the lowest inner voice and the melody;
- all voices together contain root and third (a seventh chord: third and seventh too);
- if nothing fits with three inner voices, try two, then one, then none, dropping the completeness requirement only when there are too few voices to meet it; if no bass fits, `bass=None`.

- [ ] **Step 1: Write the failing tests**

```python
C = Key(0, "major")
T = Table.load("major").get("T")

def test_tonic_under_e5():
    result = voicings(C, T, 76)
    assert Chord("T", 48, (67, 72), 76) not in result      # three inner voices
    assert Chord("T", 48, (64, 67, 72), 76) in result
    for c in result:
        assert len(c.inner) == 3 and 36 <= c.bass <= 60
        assert c.bass < c.inner[0] >= 48 and c.inner[-1] < 76
        assert {0, 4} <= {C.degree(n) for n in c.voices}

def test_low_melody_drops_voices():
    result = voicings(C, T, 52)
    assert result and all(len(c.inner) < 3 and max(c.voices) == 52 for c in result)

@pytest.mark.parametrize("melody", [36, 30])
def test_melody_at_or_below_bass_range(melody):
    assert all(c.inner == () and c.bass is None for c in voicings(C, T, melody))
```

- [ ] **Step 2:** Run; expected: FAIL (no `voicings`).
- [ ] **Step 3:** Implement with `itertools.combinations` over the sorted allowed pitches.
- [ ] **Step 4:** Run; expected: PASS.
- [ ] **Step 5:** Commit `feat(harmonizer): chord voicings`.

---

### Task 3: Hard rules

**Files:**
- Create: `harmonizer/rules.py`
- Test: `tests/harmonizer/test_hard_rules.py`

**Interfaces:**
- Consumes: Task 1.
- Produces: base `HardRule` with `relax_order: int | None = None` and `check(context: Context, candidate: Chord) -> bool` (True = allowed). Classes `NoCrossing()`, `NoParallels()`, `SeventhResolves(table)`, `ThirdNotDoubled(table)` (`relax_order=1`), `NotAllSameDirection()` (`relax_order=2`). `default_hard_rules(table) -> list[HardRule]`.

Decisions:
- Voices are paired bass to bass, melody to melody, inner voices from the top down; unpaired voices are ignored.
- Parallel: both voices move in the same direction and their interval is a fifth (mod 12 = 7) before and after, or an octave/unison (mod 12 = 0) before and after.
- `SeventhResolves` applies when the previous function has a seventh and the candidate's function differs: the function must be in `resolves_to`; every voice on the seventh moves down 1 or 2 semitones; every voice on the third moves up 1 semitone, or, for an inner voice only, down to the fifth of the new chord.
- All rules pass when there is no previous chord (`NoCrossing` and `ThirdNotDoubled` still apply).

- [ ] **Step 1: Write the failing tests** — one allowed and one rejected case per class, with C major, `ctx(previous, melody)` as a local helper:

```python
def test_parallel_fifths_with_melody_rejected():
    prev = Chord("T", 48, (52, 55, 60), 67)          # C..G
    next_ = Chord("II", 50, (53, 57, 62), 69)        # D..A
    assert not NoParallels().check(ctx(prev, 69), next_)

def test_contrary_motion_allowed():
    prev = Chord("T", 48, (55, 60, 64), 72)
    next_ = Chord("D", 43, (55, 59, 62), 74)
    assert NoParallels().check(ctx(prev, 74), next_)

def test_d7_must_resolve():
    prev = Chord("D7", 43, (59, 62, 65), 67)
    assert SeventhResolves(table).check(ctx(prev, 67), Chord("T", 48, (60, 60, 64), 67))
    assert not SeventhResolves(table).check(ctx(prev, 67), Chord("S", 41, (57, 60, 65), 67))
    assert SeventhResolves(table).check(ctx(prev, 67), Chord("D7", 47, (55, 62, 65), 67))

def test_crossing_rejected():
    assert not NoCrossing().check(ctx(None, 60), Chord("T", 36, (55, 64), 60))

def test_doubled_third_rejected():
    assert not ThirdNotDoubled(table).check(ctx(None, 76), Chord("T", 48, (55, 60, 64), 76))

def test_all_voices_same_direction_rejected():
    prev = Chord("T", 48, (52, 55, 60), 64)
    assert not NotAllSameDirection().check(ctx(prev, 65), Chord("S", 53, (57, 60, 62), 65))

def test_relax_orders():
    assert [r.relax_order for r in default_hard_rules(table)] == [None, None, None, 1, 2]
```

- [ ] **Step 2:** Run; expected: FAIL.
- [ ] **Step 3:** Implement the classes; one shared `_paired(previous, candidate)` helper.
- [ ] **Step 4:** Run; expected: PASS.
- [ ] **Step 5:** Commit `feat(harmonizer): hard rules`.

---

### Task 4: Preferences

**Files:**
- Create: `harmonizer/preferences.py`
- Test: `tests/harmonizer/test_preferences.py`

**Interfaces:**
- Consumes: Task 1.
- Produces: base `Preference(weight: float)` with `score(context, candidate) -> float` in 0..1. Classes `Change(table)`, `ContraryBass()`, `NotOnlyRoot(table)`, `SmallInnerMotion()`, `UsualSuccession(table)`, `EndsWell(table)`, `LeadingNoteNotDoubled()`. `default_preferences(table) -> list[Preference]`.

Decisions (initial weights; tune freely, the tests compare only order):

| Class | Score | Weight |
|---|---|---|
| Change | new function 1.0; same function, new bass degree 0.6; new layout 0.3; identical 0. Repeated melody note: new bass 1.0, new layout 0.6, new function 0.3 | 5 |
| ContraryBass | 1 if the bass moves against the sum of upper movement | 2 |
| NotOnlyRoot | third in bass 1 if previous bass was a root; root 0.7; fifth or seventh 0.2 | 1.5 |
| SmallInnerMotion | `1 / (1 + total semitones / 4)` | 3 |
| UsualSuccession | 0 for D or D7 → S or II, and for DD, D/VI, D/s leaving to a non-target; else 1 | 4 |
| EndsWell | T/t 1, D 0.7, S/s 0.5, VI 0.4, others 0.2 | 1 |
| LeadingNoteNotDoubled | 0 if degree 11 occurs twice, else 1 | 3 |

- [ ] **Step 1: Write the failing tests** — for each class, `better.score > worse.score` on two hand-written chords, plus:

```python
def test_repeated_note_prefers_new_bass_over_new_function():
    prev = Chord("T", 48, (64, 67, 72), 76)
    context = ctx(prev, 76)
    new_bass = Chord("T", 52, (60, 67, 72), 76)
    new_function = Chord("VI", 45, (64, 69, 72), 76)
    assert Change(table).score(context, new_bass) > Change(table).score(context, new_function)

def test_no_subdominant_after_dominant():
    prev = Chord("D", 43, (59, 62, 67), 74)
    rule = UsualSuccession(table)
    assert rule.score(ctx(prev, 72), Chord("S", 41, (57, 60, 65), 72)) == 0
```

- [ ] **Step 2:** Run; expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run; expected: PASS.
- [ ] **Step 5:** Commit `feat(harmonizer): preference rules`.

---

### Task 5: harmonize

**Files:**
- Create: `harmonizer/engine.py`
- Test: `tests/harmonizer/test_engine.py`

**Interfaces:**
- Consumes: Tasks 1–4.
- Produces:
  - `Rules(hard: list[HardRule], preferences: list[Preference])`, `default_rules(table) -> Rules`
  - `harmonize(note: int, context: Context, table: Table, rules: Rules) -> Chord` (always returns a chord; `context.melody == note`)

Order of decisions:
1. Functions for the note. None: go to step 5.
2. No previous chord: try only T, D, S (minor t, D, s) in that order and take the first function with a passing voicing; none of them holds the note: melody alone.
3. `end_of_phrase`: try T (t) if it holds the note, else D, including relaxations; if nothing passes or neither holds it, continue normally.
4. Filter by all hard rules; if empty, drop `relax_order=1`; if empty, drop 1 and 2. Score = `sum(weight * score)`. Ties: table order, then total voice movement, then `voices` tuple.
5. Fallback: previous chord with the new melody, without added voices ≥ note; no previous chord: `Chord(None, None, (), note)`.

- [ ] **Step 1: Write the failing tests** (`run(notes, key)` is a helper feeding history back in):

```python
def test_first_chord_is_tonic():
    assert run([76], C)[0].function == "T"

def test_first_note_outside_main_functions_sounds_alone():
    assert run([66], C)[0] == Chord(None, None, (), 66)

def test_every_note_changes_something():
    chords = run([76, 74, 72, 72], C)
    assert all(a.voices[:-1] != b.voices[:-1] for a, b in zip(chords, chords[1:]))

def test_note_without_function_holds_chord():
    first, second = run([76, 75], C)
    assert (second.function, second.bass, second.inner) == (first.function, first.bass, first.inner)

def test_end_of_phrase_forces_tonic_or_dominant():
    assert run([74, 72], C, end_at=1)[-1].function == "T"
    assert run([76, 74], C, end_at=1)[-1].function == "D"

def test_impossible_resolution_holds_d7():
    prev = Chord("D7", 43, (59, 62, 65), 67)
    got = harmonize(80, Context(C, 80, (prev,), False), table, default_rules(table))
    assert got.melody == 80
    assert got.function == "D7"          # G sharp only offers E chords: hold

def test_hold_removes_crossing_voices():
    prev = Chord("D7", 43, (59, 62, 65), 67)
    got = harmonize(61, Context(C, 61, (prev,), False), table, default_rules(table))
    assert all(v < 61 for v in got.voices[:-1])

@pytest.mark.parametrize("note", [36, 30])
def test_very_low_melody(note):
    assert run([note], C)[0].voices == (note,)

def test_deterministic():
    assert run([72, 74, 76, 77, 79, 72], C) == run([72, 74, 76, 77, 79, 72], C)
```

- [ ] **Step 2:** Run; expected: FAIL.
- [ ] **Step 3:** Implement `harmonize`.
- [ ] **Step 4:** Run; expected: PASS.
- [ ] **Step 5:** Commit `feat(harmonizer): choose the chord for a note`.

---

### Task 6: Looking one note ahead

**Files:**
- Create: `harmonizer/lookahead.py`
- Modify: `harmonizer/engine.py`
- Test: `tests/harmonizer/test_lookahead.py`

**Interfaces:**
- Produces:
  - `likely_next(key: Key, note: int) -> list[tuple[int, float]]` (weights sum to 1)
  - `Lookahead(table, hard: list[HardRule], weight: float = 4.0)`, a `Preference`; `default_rules` includes it.

Decisions:
- Scale degrees: major `0 2 4 5 7 9 11`, minor `0 2 3 5 7 8 10`.
- After degree 11: tonic above 0.8, same note 0.1, scale step below 0.1.
- Otherwise: step up 0.3, step down 0.3, same 0.2, third up and down 0.07 each, fourth and fifth up and down 0.015 each.
- Score: sum of the weights of the next notes that have at least one voicing passing all hard rules after the candidate; stop at the first passing voicing.
- For speed the engine runs `Lookahead` only on the 12 best candidates by the other preferences (`Preference.late: bool`, True here), and caches `voicings` with `functools.lru_cache`.

- [ ] **Step 1: Write the failing tests**

```python
def test_leading_note_expects_tonic():
    assert likely_next(C, 71)[0] == (72, 0.8)

@pytest.mark.parametrize("key,note", [(C, 72), (C, 71), (Key(9, "minor"), 69)])
def test_weights_sum_to_one(key, note):
    assert sum(w for _, w in likely_next(key, note)) == pytest.approx(1)

def test_dead_end_scores_lower():
    class RejectAfterIII(HardRule):
        def check(self, context, candidate):
            return context.previous is None or context.previous.function != "III"
    rule = Lookahead(table, [RejectAfterIII()])
    context = ctx(None, 76)
    assert rule.score(context, Chord("III", 40, (55, 59, 71), 76)) == 0
    assert rule.score(context, Chord("T", 48, (64, 67, 72), 76)) > 0.5
```

- [ ] **Step 2:** Run; expected: FAIL.
- [ ] **Step 3:** Implement; chromatic `note` uses the nearest lower scale step.
- [ ] **Step 4:** Run all of `tests/harmonizer`; expected: PASS.
- [ ] **Step 5:** Commit `feat(harmonizer): look one note ahead`.

---

### Task 7: Session

**Files:**
- Create: `harmonizer/session.py`
- Test: `tests/harmonizer/test_session.py`

**Interfaces:**
- Produces `Harmonizer(key: Key, rules_factory=default_rules)`:
  - `press(note: int) -> Chord` — the newest key is the melody; one-shot end of phrase applies to this note
  - `release(note: int) -> bool` — True when the accompaniment must stop (the last held key went up)
  - `end_phrase() -> None`
  - `set_key(key: Key) -> None`, `reset() -> None` — forget history, held keys and the phrase flag
  - history keeps the last 4 chords
- The caller sends the chord to the pedal or not from `Chord.bass`; nothing here knows about outputs.

- [ ] **Step 1: Write the failing tests**

```python
def test_releasing_older_key_changes_nothing():
    h = Harmonizer(C); h.press(72); h.press(74)
    assert h.release(72) is False
    assert h.release(74) is True

def test_release_of_unknown_key():
    assert Harmonizer(C).release(72) is False

def test_history_survives_release():
    h = Harmonizer(C); first = h.press(76); h.release(76)
    assert h.press(76) != first

def test_set_key_and_reset_forget_everything():
    h = Harmonizer(C); first = h.press(76); h.end_phrase()
    h.set_key(C)
    assert h.press(76) == first

def test_end_phrase_acts_once():
    h = Harmonizer(C); h.press(74); h.end_phrase()
    assert h.press(72).function == "T"
    assert h._end_of_phrase is False

def test_same_key_pressed_twice():
    h = Harmonizer(C); h.press(72); h.press(72)
    assert h.release(72) is True
```

- [ ] **Step 2:** Run; expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run; expected: PASS.
- [ ] **Step 5:** Commit `feat(harmonizer): session for key presses`.

---

### Task 8: Whole-melody checks and a listening tool

**Files:**
- Create: `tests/harmonizer/test_melodies.py`, `tools/dev/harmonize.py`, `harmonizer/README.md`
- Modify: `CLAUDE.md` (the command and a short `harmonizer/` section)

**Interfaces:**
- `python -m tools.dev.harmonize --key C --mode major --notes "E5 D5 C5 . G4" [--midi out.mid]`: prints one line per note (function, then the voices from bass to melody); `.` marks the end of phrase before the next note; `--midi` writes each chord as a half second, using the file writer in `midi/recorder.py`.

- [ ] **Step 1: Write the tests**

```python
MELODIES = {
    "scale": [60, 62, 64, 65, 67, 69, 71, 72, 71, 69, 67, 65, 64, 62, 60],
    "leaps": [72, 79, 64, 77, 71, 60, 84, 72],
    "repeats": [67] * 12,
    "chromatic": [72, 73, 74, 75, 76, 78, 79, 80, 81, 82],
}
```

For every melody, major and minor, all 12 tonics: each consecutive pair passes `NoCrossing`, `NoParallels` and `SeventhResolves` (held chords included); a second run is identical. Timing: 200 presses of a random-but-seeded diatonic melody, each under 0.05 s.

- [ ] **Step 2:** Run; fix whatever fails in the module that owns it. If the timing fails, lower the lookahead candidate count from 12.
- [ ] **Step 3:** Write the tool and the README (package, public API, how to add a rule or a table).
- [ ] **Step 4:** Run the tool on `E5 D5 C5 . G4 A4 B4 . C5` with `--midi build/harmonizer.mid`; expected: 7 lines and a file for the owner to listen to.
- [ ] **Step 5:** Commit `feat(harmonizer): melody checks and listening tool`.
