# Voice Presets from Stop Names Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A synth voice sounds as its name suggests, and hand settings still win.

**Architecture:** A numpy-free table in `sound/synth/presets.py` maps a name to parameter values. The app overlays the voice's hand settings on it and sends the engine the result, so the engine only learns three new parameters, built into the pipe tables in Python.

**Tech Stack:** Python 3.11+, numpy (pipe tables only), PySide6, pytest.

**Spec:** `docs/specs/2026-12-22-voice-name-presets-design.md`

## Global Constraints

- No Rust change, no `API_VERSION` bump.
- Voice type and footage are never changed; Sampler mode is unaffected.
- `presets.py` and `params.py` stay numpy-free (the app imports them).
- New parameters: `detune_cents` -30..30, `quint` 0..1, `nasal` 0..1, all default 0; at 0 the rendered pipes are exactly as today.
- Every value of the spec's two tables is copied as written; results are clamped to `PARAM_SPECS`.
- Only the first suffix of `solo`, `major`, `minor`, `klein` applies.
- Known failures, also on `main`: `tests/test_engine_benchmark.py::test_no_loss_at_1000_msgs_per_second_mixed`, `::test_keyboard_path_p99_under_2ms`.

## Review Focus

1. "Stopped Diapason" is a flute: no principal preset (`suggest` returns `None`). Task 2.
2. Compounds not in the table ("Rohrflöte", "Waldflöte", "Rauschquint", "Octavin") stay unchanged. Task 2.
3. "Violoncello" is a Cello, not a Violon. Task 2.
4. Opening "Parameters..." and closing it stores nothing. Task 4.
5. A detuned voice whose name is changed back to a plain one returns to concert pitch while the key is held. Task 3.

---

### Task 1: Three new synth parameters

**Files:**
- Modify: `sound/synth/params.py`, `sound/synth/pipe.py`, `sound/voice.py`
- Test: `tests/sound/test_synth_pipe.py`, `tests/sound/test_voice.py`

**Interfaces:**
- Produces: `PARAM_SPECS` keys `detune_cents`, `quint`, `nasal` (all `advanced=True`, labels "Detune", "Quint", "Nasal").
- Produces: `build_pipe_data(..., rank_gain, sample_rate, quint: float = 0.0, nasal: float = 0.0)`; `SynthPipe(..., choruses, params: Mapping[str, float] = {})`.
- Produces: `Voice.set_synth` returns `True` when `detune_cents`, `quint`, `nasal` or a mixture's chorus count changed.

- [ ] **Step 1: Write the failing tests**

```python
# test_synth_pipe.py
def _pipe(**params):
    return SynthPipe(1, "principal", Fraction(8), 60, EQUAL_440, 48000, 0, params)

def _harmonics(pipe):
    tables = pipe.layers()[0].source().tables   # use the accessor the neighbouring tests use
    return np.abs(np.fft.rfft(tables, axis=1)).sum(axis=0)[1:33]

def test_zero_timbre_params_leave_tables_unchanged():
    assert np.array_equal(_harmonics(_pipe()), _harmonics(_pipe(quint=0.0, nasal=0.0)))

def test_detune_shifts_the_pipe_frequency():
    assert _pipe(detune_cents=7.0).frequency == pytest.approx(_pipe().frequency * 2 ** (7 / 1200))

def test_quint_raises_the_third_harmonic_at_equal_power():
    a, b = _harmonics(_pipe()), _harmonics(_pipe(quint=1.0))
    assert b[2] / b[0] == pytest.approx(4.0 * a[2] / a[0], rel=1e-3)
    assert np.sum(b ** 2) == pytest.approx(np.sum(a ** 2), rel=1e-3)

def test_nasal_lifts_harmonics_around_1200_hz():
    a, b = _harmonics(_pipe()), _harmonics(_pipe(nasal=1.0))
    assert b[4] / b[0] > 2.0 * a[4] / a[0]          # 5 x 261.6 Hz
    assert np.sum(b ** 2) == pytest.approx(np.sum(a ** 2), rel=1e-3)

# test_voice.py
@pytest.mark.parametrize("name", ["detune_cents", "quint", "nasal"])
def test_timbre_params_rebuild_pipes(name):
    v = Voice(1, "P", "principal", Fraction(8), 48000)
    first = v.pipe(60)
    assert v.set_synth({name: 0.5}) is True and v.pipe(60) is not first
    assert v.set_synth({}) is True
```

- [ ] **Step 2: Run** `python -m pytest tests/sound/test_synth_pipe.py tests/sound/test_voice.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.** Gains applied to `amps` before the power normalisation: harmonic 3 `× (1 + 3·quint)`; every harmonic `× (1 + 3·nasal·exp(-0.5·(log2(n·f0/1200)/0.5)²))`. Detune multiplies every rank frequency by `2**(cents/1200)`.
- [ ] **Step 4: Run** the same command. Expected: PASS.
- [ ] **Step 5: Commit** `feat(sound): per-voice detune, quint and nasal parameters`.

---

### Task 2: Name presets

**Files:**
- Create: `sound/synth/presets.py`
- Test: `tests/sound/test_synth_presets.py`

**Interfaces:**
- Consumes: `clean_params`, `PARAM_SPECS` (Task 1).
- Produces: `Suggestion(family: str, suffix: str | None, params: dict[str, float])` (frozen dataclass, absolute parameter values = default + spec offsets); `suggest(name: str, voice_type: str, footage: Fraction | None) -> Suggestion | None`; `effective_params(name, voice_type, footage, overrides: Mapping[str, float]) -> dict[str, float]` = `clean_params({**suggestion, **overrides})`.

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("name,family", [
    ("Prinzipal 8'", "Principal"), ("Pryncypał", "Principal"), ("Principalbass", "Principal"),
    ("Open Diapason", "Diapason"), ("Montre", "Montre"), ("Oktav", "Octav"), ("Choralbass", "Choral"),
    ("Quintbass", "Quint"), ("Quintadena", "Quintade"), ("Traversflöte", "Traversflöte"),
    ("Hohlgedackt", "Holzflöte"), ("Flûte Harmonique", "Flute harmonique"), ("Doppelgedackt", "Doppelgedackt"),
    ("Floete", "Flöte"), ("Flotenbass", "Flöte"), ("Lieblich Gedact", "Gedackt"), ("Untersatz", "Untersatz"),
    ("Subbass", "Subbass"), ("Zartbass", "Echobass"), ("Gemshorn", "Gemshorn"), ("Viola da Gamba", "Gamba"),
    ("Salicetbass", "Salicional"), ("Aeoline", "Aeoline"), ("Voix Céleste", "Vox Celeste"),
    ("Vox Coelestis", "Vox Celeste"), ("Contrabass", "Contrabass"), ("Violonbass", "Violon"),
    ("Violoncello", "Cello"), ("Mixtur", "Mixtur"), ("Scharff", "Scharf"), ("Cymbel", "Cymbel"),
    ("Cornet", "Cornett"), ("Posaune", "Bombarde"), ("Trompette harmonique", "Trompette harmonique"),
    ("Trompete", "Trompette"), ("Clairon", "Clairon"), ("Cromorne", "Krummhorn"), ("Hautbois", "Oboe"),
    ("Clarinette", "Clarinet"), ("Fagot", "Fagott"), ("Rankett", "Dulzian"), ("Regał", "Regal"),
    ("Vox Humana", "Vox Humana"),
])
def test_family(name, family):
    assert suggest(name, "principal", None).family == family

@pytest.mark.parametrize("name", ["Stopped Diapason", "Rohrflöte", "Waldflöte", "Rauschquint", "Octavin",
                                  "Głos 1", ""])
def test_unknown(name):
    assert suggest(name, "flute", None) is None

def test_schalmey_follows_the_voice_type():
    assert suggest("Schalmei", "string", None).params == pytest.approx(
        {"volume_db": -1, "brightness": 0.65, "aggression": 0.35, "width": 0.5})
    assert suggest("Schalmei", "reed", None).params["nasal"] == 0.2

def test_values_and_one_suffix():
    assert suggest("Montre", "principal", None).params["brightness"] == pytest.approx(0.42)
    solo = suggest("Principal solo major", "principal", None)
    assert solo.suffix == "solo" and solo.params["volume_db"] == 5.0
    assert suggest("Regal klein", "reed", None).params["volume_db"] == -16.0

@pytest.mark.parametrize("name,count", [("Mixtur", 4), ("Mixtur 5x", 5), ("Mixtur 6 fach", 6),
                                        ("Scharf 4 f", 4), ("Cymbel", 3), ("Cornett", 3)])
def test_rank_count(name, count):
    assert suggest(name, "mixture", Fraction(2)).params["choruses"] == count

def test_hand_values_win_even_at_the_default():
    got = effective_params("Dulzian", "reed", None, {"brightness": 0.5, "volume_db": 2.0})
    assert "brightness" not in got and got["volume_db"] == 2.0 and got["nasal"] == 0.7
```

`choruses` appears in `params` only for `voice_type == "mixture"`.

- [ ] **Step 2: Run** `python -m pytest tests/sound/test_synth_presets.py -q`. Expected: FAIL (no module).
- [ ] **Step 3: Implement.** Casefold, strip accents (NFKD, plus `ł` -> `l`), then an ordered list of `(family, pattern, values)`, specific before general, patterns anchored at word starts (`\bflute`, `\bquint(?:e|bass)?\b`, `\boct?k?av(?:e|bass)?\b`); "stopped diapason" matches nothing. Rank count `(\d)\s*(?:x|fach|f\.?)(?![a-z])`.
- [ ] **Step 4: Run** the same command. Expected: PASS.
- [ ] **Step 5: Commit** `feat(sound): voice presets from stop names`.

---

### Task 3: Precedence in the model and the engine feed

**Files:**
- Modify: `sound/synth/params.py`, `organizer/models/organ_objects.py:104,476`, `organizer/services/organ_components/voices.py:123`, `organizer/services/sound_service.py:195` (`_voice_message`)
- Test: `tests/sound/test_synth_params.py`, `tests/test_sound_service.py`, the file that tests voice persistence of `synth`

**Interfaces:**
- Consumes: `effective_params` (Task 2).
- Produces: `clean_overrides(raw) -> dict[str, float]` in `params.py`: like `clean_params` but keeps values equal to the default. `Voice.synth` in the model and the profile holds overrides; `_voice_message` sends `effective_params(voice.name, voice.voice_type.value, footage, voice.synth)`.

- [ ] **Step 1: Write the failing tests**
  - `test_clean_overrides_keeps_defaults`: `clean_overrides({"brightness": 0.5, "x": 1}) == {"brightness": 0.5}`.
  - a profile with a voice `synth={"brightness": 0.5}` keeps it through save and load.
  - `test_voice_message_carries_the_name_preset`: a voice "Dulzian" without settings is sent with `("nasal", 0.7)`; renamed to "Głos", the next `VoiceChanged` has `synth=()`.
  - engine side (Review Focus 5): after a held note on a "detune 7" voice, `VoiceChanged` with `synth=()` restarts it at concert pitch (follow the chorus-change test at `tests/sound/test_core.py:448`).
- [ ] **Step 2: Run** `python -m pytest tests/sound tests/test_sound_service.py -q`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement.** `_voice_message` parses the footage with the same `parse_footage` the engine uses.
- [ ] **Step 4: Run** `python -m pytest -q -m "not slow"`. Expected: only the known failures.
- [ ] **Step 5: Commit** `feat: voices sound as their names suggest`.

---

### Task 4: Dialog and documentation

**Files:**
- Modify: `organizer/ui/dialogs/synth_params_dialog.py`, `sound/README.md`, `README.md`, `CLAUDE.md`
- Test: `tests/test_synth_params_dialog.py`

**Interfaces:**
- Consumes: `suggest`, `effective_params`, `clean_overrides`.
- Produces: label `QLabel#synth-from-name` ("From name: Principal, major", hidden without a suggestion); advanced sliders `synth-detune_cents`, `synth-quint`, `synth-nasal` (detune -30..30 as "+7 ct", the others 0..100 %); button `synth-reset` reads "Reset to suggestion".

- [ ] **Step 1: Write the failing tests**
  - a voice "Dulzian": sliders show 20 % brightness, `-5.0 dB`, nasal 70 %; after open and close `voice.synth == {}`.
  - moving only the volume slider stores only `{"volume_db": ...}`.
  - moving brightness to 50 % stores `{"brightness": 0.5}`.
  - reset leaves `voice.synth == {}` and sliders back at the suggestion.
  - the label text for "Principal major" is `From name: Principal, major`.
- [ ] **Step 2: Run** `python -m pytest tests/test_synth_params_dialog.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.** Each control's change commits `{**voice.synth, its_name: its_value}`; `_load` shows `resolved(effective_params(...))`; Revert restores the opening overrides. Update the three documents (the voice parameter paragraphs).
- [ ] **Step 4: Run** `python -m pytest -q -m "not slow"`. Expected: only the known failures.
- [ ] **Step 5: Commit** `feat(ui): parameters dialog shows the name preset`.
