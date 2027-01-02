# Mixture ranks and breaks Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Mixture stops get editable ranks (type, footage), defaults from their name, and computed breaks.

**Architecture:** A numpy-free `sound/synth/mixture.py` owns ranks, defaults and breaks. A voice stores only hand-set `ranks`/`repeats`; they travel in `VoiceAdded/Changed` to `SynthPipe`, which already builds one layer per rank.

**Tech Stack:** Python, PySide6, numpy (sound process only). No Rust change.

**Spec:** `docs/superpowers/specs/2027-01-02-mixture-ranks-design.md`

## Global Constraints

- Rank types `flute`, `string`, `principal`, `reed`; 1..10 ranks; footage text as `parse_footage` accepts.
- Ladder (feet): 16, 10 2/3, 8, 5 1/3, 4, 2 2/3, 2, 1 1/3, 1, 2/3, 1/2, 1/3, 1/4.
- A pipe may not be higher than 2' on MIDI key 96: `key + 12*log2(8/footage) <= 120 + 1e-6`.
- `ProfileStore.VERSION = 20`; `"ranks"` and `"repeats"` written only when set.
- `sound/` never imports `organizer`; `mixture.py` stays numpy-free.
- Tests: full run into `build/test.log` with the progress window, real-set test files ignored.

## Review Focus

1. A very high footage on a top key (rank 1/4' at key 96): breaks must terminate and stay distinct.
2. A hand set with a duplicate rank (2' twice): both sound, no layer `source_key` collision.
3. Renaming a stop with hand-set ranks keeps them; without them the ranks follow the new name.
4. An old profile with `choruses` in `synth` keeps that rank count.
5. Changing a voice's type away from mixture keeps the stored ranks and ignores them.

---

### Task 1: Ranks, defaults and breaks

**Files:** Modify `sound/synth/mixture.py`; test `tests/sound/test_synth_mixture.py` (replace the old composition/BREAKS tests); remove the `mixture-breaks` patch target in `tools/voice_fit` if it imports `BREAKS`.

**Produces:**
- `Rank = tuple[str, str]  # (voice type, footage text)`
- `default_ranks(name: str, footage: Fraction | None, count: int | None) -> tuple[Rank, ...]` (`count` = from `presets._rank_count`, else `choruses`; `None` = 4 if footage is None or >= 2 else 3; footage `None` = 2')
- `default_repeats(name: str) -> bool` (`False` for Cornett)
- `sounding(note: int, ranks: Sequence[Rank], repeats: bool) -> tuple[Rank, ...]`, sorted lowest pitch first
- `rank_gains` unchanged

- [ ] Write failing tests:

```python
def test_mixture_2_foot_four_ranks():
    ranks = mixture.default_ranks("Mixtur", Fraction(2), 4)
    assert [f for _t, f in ranks] == ["2", "1 1/3", "1", "2/3"]

def test_breaks():
    ranks = mixture.default_ranks("Mixtur", Fraction(2), 4)
    feet = lambda n: [f for _t, f in mixture.sounding(n, ranks, True)]
    assert feet(76) == ["2", "1 1/3", "1", "2/3"]
    assert feet(77) == ["2 2/3", "2", "1 1/3", "1"]
    assert feet(85) == ["4", "2 2/3", "2", "1 1/3"]
    assert feet(89) == ["5 1/3", "4", "2 2/3", "2"]
    assert [f for _t, f in mixture.sounding(96, ranks, False)] == ["2", "1 1/3", "1", "2/3"]

def test_cornett():
    ranks = mixture.default_ranks("Cornett", Fraction(8, 3), None)
    assert ranks == (("flute", "8"), ("principal", "4"), ("flute", "2 2/3"),
                     ("flute", "2"), ("flute", "1 3/5"))
    assert not mixture.default_repeats("Cornett 4 fach")

def test_a_tierce_drops_an_octave_alone():
    got = mixture.sounding(96, (("principal", "2 2/3"), ("principal", "1 3/5")), True)
    assert ("principal", "3 1/5") in got
```

- [ ] Add a test per Review Focus 1: `sounding(96, (("principal", "1/4"),) * 2, True)` returns two ranks within the limit.
- [ ] Run `python -m pytest tests/sound/test_synth_mixture.py -q`, expect failures.
- [ ] Implement; remove `LADDER`-index code, `BREAKS`, `MIX_TOP_HZ`, `composition`. Keep `default_choruses`.
- [ ] Tests pass; commit `feat(sound): mixture ranks, defaults and breaks`.

### Task 2: Pipe, voice and protocol

**Files:** Modify `sound/synth/pipe.py`, `sound/voice.py`, `sound/protocol.py`, `sound/core.py`, `sound/fit/fitter.py`, `sound/fit/render.py`; tests `tests/sound/test_synth_pipe.py`, and the core test that covers `VoiceChanged`.

**Consumes:** Task 1.

**Produces:**
- `VoiceAdded/Changed.ranks: tuple[tuple[str, str], ...] = ()` (`()` = default), `.repeats: bool | None = None`
- `SynthPipe(..., correction=None, name: str = "", ranks: tuple = (), repeats: bool | None = None)`
- `Voice.set_ranks(name, ranks, repeats) -> bool` (`True` = pipes rebuilt)

Rules: rank frequency = `tuning.pipe_frequency`-equivalent from the key frequency (`key * 8 / footage`) times detune; `principal` ranks use voicing `"mixture"`, the others their own; layer key `("synth", voice_id, note, index)` so equal ranks do not collide.

- [ ] Failing tests: a Cornett pipe has 5 layers, one at 5x the key frequency; two `2'` ranks give two distinct `source_key`s; a `VoiceChanged` with new ranks rebuilds a held mixture note; a flute voice ignores `ranks`.
- [ ] Implement; `pytest tests/sound -q` passes; commit.

### Task 3: Model, profile and service

**Files:** Modify `organizer/models/organ_objects.py`, `organizer/models/serialization.py` (if voices are read there), `organizer/services/profile_store.py`, `organizer/services/organ_components/voices.py`, `organizer/services/organ_service.py`, `organizer/services/sound_service.py`, `organizer/services/organ_components/locking.py` users; tests `tests/test_mixture_ranks_app.py`, `tests/test_locked_instrument.py`, golden (`ORGANIZER_UPDATE_GOLDEN=1`, version only).

**Produces:** `Voice.ranks: tuple[tuple[str, str], ...] = ()`, `Voice.repeats: bool | None = None`; `OrganService.set_voice_ranks(voice_id: int, ranks, repeats: bool | None) -> None` (`@definition`, deferred save like `set_voice_synth`; raises `ValueError` on a bad type, footage or more than 10 ranks).

- [ ] Failing tests: round trip through a profile; keys absent when unset; version 19 profile loads; locked profile raises `ProfileLockedError`; rename keeps hand ranks (Review Focus 3); type change keeps them (5); `effective_params` with `choruses` still sets the count (4).
- [ ] Implement, run, commit.

### Task 4: Rank editor

**Files:** Create `organizer/ui/widgets/rank_editor.py`; modify `organizer/ui/dialogs/synth_params_dialog.py` (remove `synth-choruses`), `tools/stage.py` if the dialog's optional files are listed there; tests `tests/test_synth_params_dialog.py`.

**Produces:** `RankEditor(QWidget)` with `set_ranks(ranks, repeats)`, signal `edited(tuple, bool)` and `reset_requested`; object names `rank-type-<i>`, `rank-footage-<i>`, `rank-remove-<i>`, `rank-add`, `rank-reset`, `rank-repeats`. Uses `SafeComboBox`.

- [ ] Failing tests: a Cornett dialog shows 5 rows; removing one calls `set_voice_ranks` with 4; reset stores `()`/`None`; add is disabled at 10, remove at 1; bad footage text is not stored; all disabled when locked.
- [ ] Implement, run, commit.

### Task 5: Docs and full check

**Files:** Modify `CLAUDE.md` (mixture paragraph, profile version), `sound/README.md`, `docs/manual-todo.md`.

- [ ] Update them; run the full suite; render `python -m tools.dev.render_synth --type mixture --notes 36,76,77,89` and send the files to the owner to listen to; commit.
