# Voice presets from stop names

## Intent

Voices of one type sound alike: a "Prinzipal", a "Montre" and a "Diapason" are the same principal. Give each
synth voice a sound suggested by its name, so a specification sounds varied without setting every voice by hand.

## Goals and non-goals

- The suggestion is computed live (approach A): a voice without hand settings sounds as its name says,
  in existing profiles too. A parameter set by hand wins over the suggestion.
- It changes only the sound. Voice type and footage are never changed.
- Synth mode only; the Sampler is unaffected. No Rust change, no `API_VERSION` bump.
- Not included: the French Cornet (5th harmonic), user rule files, changing the loaded stop list.
- Failure would be: a name silently matching the wrong family, or a hand setting being overridden.

## Approaches considered

1. One name, one preset: predictable, but every variant ("Flauto dolce") needs its own entry.
2. **Family plus one suffix (chosen).** A family gives the base, at most one suffix corrects it.
3. Variant 2 plus a user JSON file: more control, more work; can be added later.

## Matching

`sound/synth/presets.py` (no numpy, imported by the app):
`suggest(name, voice_type, footage) -> Suggestion(family, suffix, params)`.

- Name compared casefolded with accents folded (`Flöte` = `floete` = `flote`, `Celeste` = `céleste`).
- Families are tried from the most specific (`Doppelgedackt` before `Gedackt`, `Flute harmonique` before `Flute`,
  `Quintade` before `Quint`). A `bass` ending does not change the family except where listed.
- `Schalmey` is in both the strings and the reeds: the voice type decides.
- Suffixes `solo`, `major`, `minor`, `klein`: whole words; only the first found applies.
- Rank counts `5x`, `5 fach`, `5 f` set `choruses` of a mixture (2..6).
- Unknown name: no suggestion, the voice sounds as today.

## Values

Offsets from the defaults. `vol` in dB; `br` (brightness), `ag` (aggression, used for "resonant") and
`wd` (width) on the 0..1 sliders. These are starting values chosen by hand, not measured.

| family (names) | vol | br | ag | wd | other |
|---|---|---|---|---|---|
| Principal, Prinzipal, Pryncypał, Principalbass | +2 | 0 | 0 | 0 | |
| Diapason | +2 | 0 | 0 | +0.15 | |
| Montre | +2 | -0.08 | 0 | +0.25 | |
| Octav | 0 | 0 | 0 | 0 | |
| Choral | 0 | 0 | 0 | 0 | |
| Quint, Quintbass | 0 | -0.08 | 0 | 0 | |
| Traversflöte | 0 | +0.12 | +0.20 | 0 | |
| Holzflöte, Holzgedackt, Hohlflöte, Hohlgedackt | 0 | -0.05 | 0 | +0.10 | |
| Flute harmonique | +1 | +0.05 | +0.20 | +0.10 | |
| Doppelgedackt | +2 | -0.20 | 0 | 0 | |
| Flöte, Flote, Floete, Flute | +1 | +0.05 | +0.05 | 0 | |
| Gedackt, Gedakt, Gedact | 0 | 0 | 0 | 0 | |
| Untersatz | +3 | 0 | 0 | 0 | |
| Subbass | +2 | 0 | 0 | 0 | |
| Echobass, Zartbass | -6 | -0.08 | -0.10 | 0 | |
| Quintade, Quintaden, Quintadena | -3 | 0 | 0 | 0 | quint 0.6 |
| Gemshorn | -3 | -0.10 | 0 | 0 | |
| Gamba, Gambe | +2 | +0.05 | +0.20 | 0 | |
| Schalmey (string) | -1 | +0.15 | -0.15 | 0 | |
| Salicional, Salicet, Salicionale | -1 | 0 | 0 | 0 | |
| Aeoline | -9 | -0.12 | -0.15 | 0 | |
| Vox/Voix Celeste, Celestis, Coelestis | -9 | -0.12 | -0.15 | 0 | detune +7 |
| Contrabass | +2 | 0 | 0 | 0 | |
| Violon, Violonbass | +1 | 0 | 0 | 0 | |
| Cello | 0 | 0 | 0 | 0 | |
| Mixtur, Mixture | 0 | 0 | 0 | 0 | 4 ranks |
| Scharf, Scharff | 0 | +0.08 | 0 | 0 | 3 ranks |
| Cymbel, Zimbel | -1 | +0.12 | 0 | 0 | 3 ranks |
| Cornett, Cornet | 0 | 0 | 0 | 0 | 3 ranks |
| Bombarde, Posaune | +4 | -0.18 | +0.15 | +0.10 | |
| Trompette harmonique | -1 | -0.08 | -0.05 | 0 | |
| Trompette, Trompete, Trumpet | +1 | +0.12 | +0.10 | 0 | |
| Clairon | +1 | +0.20 | +0.10 | 0 | |
| Schalmey (reed) | -1 | +0.02 | 0 | 0 | nasal 0.2 |
| Krummhorn, Cromorne, Krumhorn | -3 | +0.02 | +0.10 | 0 | nasal 0.5 |
| Oboe, Hautbois | -2 | 0 | 0 | 0 | nasal 0.25 |
| Clarinette, Clarinet, Klarnet | -1 | -0.06 | -0.05 | +0.15 | |
| Fagott, Fagot | -1 | -0.20 | 0 | 0 | |
| Dulzian, Dulcian, Rankett | -5 | -0.30 | 0 | 0 | nasal 0.7 |
| Regal | -7 | 0 | 0 | 0 | nasal 1.0 |
| Vox Humana, Vox Humaine | -7 | 0 | 0 | 0 | nasal 1.0, beat 7 |

| suffix | vol | br | ag |
|---|---|---|---|
| solo | +3 | 0 | +0.15 |
| major | 0 | +0.06 | +0.08 |
| minor | 0 | -0.06 | -0.08 |
| klein | -9 | 0 | 0 |

A mixture's chorus count from the family applies only when the name has no rank count. Results are clamped to
the ranges of `PARAM_SPECS`.

## New synth parameters

All three are built into the pipe tables in Python (`sound/synth/pipe.py`), so a change rebuilds the voice's
pipes (held notes restart, as for `choruses`). They appear under Advanced in "Parameters...".

| parameter | range | meaning |
|---|---|---|
| `detune_cents` | -30..30 | the whole voice is tuned off concert pitch (beats against other voices) |
| `beat_cents` | 0..20 | a second, detuned copy of each pipe in the same voice, so it undulates on its own |
| `quint` | 0..1 | raises the 3rd harmonic |
| `nasal` | 0..1 | a formant around 1.2 kHz |

Vox Celeste uses `detune_cents` and beats when drawn with Aeoline, as on a real organ. Vox Humana uses
`beat_cents`, because it should undulate by itself. The copy doubles that voice's pipe count, and its level is
split so loudness does not change.

## Storage, precedence and UI

- `Voice.synth` holds only hand settings. A parameter present there wins; an absent one comes from the
  suggestion, then from the default. A hand value equal to the default is kept (today it is dropped), so
  "darker by name" can be set back to neutral. Old profiles need no migration: their stored values are all
  hand settings.
- `SoundService` sends the engine the effective parameters. Renaming a voice or changing its type recomputes
  them.
- "Parameters..." shows effective values and the matched family (for example "From name: Principal, major").
  Moving a slider stores only that parameter. "Reset to defaults" becomes "Reset to suggestion".

## Testing

- Matching: every name in the table, accent and spelling variants, specificity order, both `Schalmey` types,
  suffixes (only one), rank counts, unknown names.
- Precedence: a hand value beats the suggestion, including a value equal to the default; rename updates.
- Synth: each new parameter changes the tables or ranks as described and keeps loudness; zero leaves the
  rendered pipes as today.
- Dialog: shows effective values, stores only touched sliders, reset returns to the suggestion.

## Left to the implementer

Regular expressions, module split, the exact gain curves of `quint` and `nasal`, `README` wording.
