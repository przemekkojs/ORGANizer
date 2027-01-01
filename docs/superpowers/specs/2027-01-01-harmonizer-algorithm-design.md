# Harmonizer, version 1: the algorithm

2027-01-01. "(owner)" marks what the owner asked for or decided, "(call)" a
choice made while writing; any call may be overturned.

## Intent

The organist plays a hymn melody and the Harmonizer adds the accompaniment
live (owner). It is used at Mass, under congregational singing, so
predictability and the absence of harmonic errors come before variety (owner).

The same melody in the same key from the same starting state always gives the
same chords. There is no randomness.

## Scope

Version 1 (owner):

- one keyboard, one melody voice;
- the organist sets the key; major and minor only;
- five voices: the melody and four added ones;
- every melody note may change the harmony;
- an "end of phrase" button.

Later releases, not designed here: assignable keyboards, a variable number of
voices and selectable modes, rhythm (with passing notes and suspensions),
modulations, church modes as separate rule and chord tables.

Also not designed here: the Harmonizer tab, the Console button, and which
editions include it (owner: not all of them). The module is Python (owner),
with no Qt in the algorithm (call).

## Approaches

| | Approach | Trade-off |
|---|---|---|
| A | Choose the best chord for the current note only | Simple, but can run into dead ends |
| **B** | **Also judge how well each chord leads on to the likely next notes** | Fewer dead ends, still repeatable, more tuning (owner's choice) |
| C | A hand-written table of chord progressions | Most predictable, rigid, removable rules lose their point |

## Input

- A new key press is one melody note. If keys overlap, the newest is the melody
  (call).
- The chord is chosen and sounded at the press, with no delay (call).
- Releasing the last key releases the accompaniment. The previous chord is
  still remembered (call).
- The memory is cleared by a key change, Panic and switching the Harmonizer off
  (call).

## Output

A chord is a function plus concrete pitches (call).

- The melody is the top voice. No added voice crosses above it (owner).
- Three inner voices in close position under the melody, not below c (MIDI 48).
- The bass is separate and low, C to c1 (MIDI 36 to 60), below the inner voices
  (owner; exact ranges are a call).
- The bass can be sent to the pedal instead (owner).
- When a low melody leaves no room, voices are dropped, never crossed (call).

## Chords

The note-to-function table is data, not code, so later scales can add their own
(call). Vocabulary: T, S, D, D7, II, III, VI (owner).

C major:

| Note | Functions |
|---|---|
| C | T, S, VI |
| D | II, D, D7 |
| E | T, III, VI |
| F | S, II, D7 |
| G | T, D, D7, III |
| A | S, II, VI |
| B | D, D7, III |
| F sharp | dominant of D (D, D7 chord) (call) |
| G sharp | dominant of VI (E, E7 chord) (call) |

A minor (call):

| Note | Functions |
|---|---|
| A | t, s, VI |
| B | D, D7, II (diminished) |
| C | t, III, VI |
| D | s, D7, II |
| E | t, D, D7, III |
| F | s, VI, II |
| F sharp | S major (Dorian sixth) |
| G | III, d (minor dominant) |
| G sharp | D, D7 |
| C sharp | dominant of s (A, A7 chord) |
| D sharp | dominant of D (B, B7 chord) |

Other keys are transpositions. A note with no entry keeps the previous chord.

Borrowed chords such as A flat major in C major are a later, optional set
(owner).

## Choosing a chord

1. Take the functions the table gives for the note.
2. Generate their voicings within the ranges.
3. Hard rules reject voicings.
4. Preference rules score the rest.
5. The highest score wins. Ties are settled by a fixed order, table order first
   and then lowest total voice movement (call).

The **first chord** is T, S or D, whichever holds the note, preferred in the
order T, D, S (order is a call). A first note outside these sounds alone.

A phrase ends with the root in the bass when possible, and a fifth in the bass
is avoided everywhere (calls, after review).

## Rules

Each rule is a separate object that can be added to or removed from the list
(owner). It receives a context (key, melody note, previous melody note,
previous chords, end-of-phrase flag) and a candidate. A hard rule answers yes
or no; a preference returns a score (owner agreed to the two kinds).

**Never broken** (owner):

- no voice above the melody;
- no parallel fifths or octaves, melody included;
- the seventh of a chord is never doubled (call, after review);
- a D7 resolves correctly when the harmony leaves it. Keeping or revoicing the
  same D7 is not leaving it (call). Correct means it goes to T or VI (for a
  secondary dominant, to the chord it belongs to), the seventh steps down and
  the third steps up; in an inner voice the third may instead fall to the fifth
  of the next chord. The melody counts as whichever chord tone it holds (call).

**Relaxed only when nothing passes, in this order** (owner):

1. the third is not doubled;
2. not all voices move in the same direction.

**Preferences** (owner):

- the bass moves against the upper voices;
- chords do not always stand on the root;
- inner voices move as little as possible;
- usual successions, for example no S after D;
- the harmony changes, best first: another function, then another bass note of
  the same function, then another layout of the upper voices. A repeated melody
  note starts from the second;
- the chord is a good place to end, or leads easily to the tonic;
- the leading note is not doubled (call).

Weights are set while tuning; they are left to the builder.

## Looking one note ahead

For each candidate, the likely next melody notes are listed with weights. After
the leading note it is mainly the tonic; otherwise mostly the neighbouring
scale steps, then the same note, then leaps (call). The candidate gains score
for the share, by weight, of those notes that have at least one chord passing
the hard rules after it. This is one more preference and can be switched off.

## Ending a phrase

Two layers (owner):

- the preference for chords that end well is always on;
- the "end of phrase" button, pressed before the last note, makes that note
  end the phrase: T if the note belongs to it, otherwise D. If it belongs to
  neither, the ordinary choice applies (call). The button acts once.

The chord under the note before last is already sounding, so a full S-D-T
cadence is not guaranteed. The hard rules still apply.

## When nothing passes

1. Relax the two relaxable rules, in order.
   Then try the same with two and with one inner voice (call, after review).
2. Keep the previous chord, removing any voice that would break a hard rule
   against the new melody note. The melody always sounds.

## Checking it

The algorithm needs no MIDI or interface to run, so it is tested by feeding it
melodies and keys: no hard rule is ever broken, the same input gives the same
output, and each rule has its own tests. Whether it sounds right is judged by
the organist on real hymns.
