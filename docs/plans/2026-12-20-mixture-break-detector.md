# Mixture Break Detector Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Detect, from recordings of any mixture, the notes where its rank set shifts and the ranks of each segment, and let the engine use that table.

**Architecture:** `tools/voice_fit/breaks.py` (numpy, offline) builds a notes x harmonics dB map (`metric.avg_spectrum`), segments it by dynamic-programming change-point detection, then fits each segment's pooled median profile with NNLS over integer harmonics. The result becomes a `BREAKS` table in `sound/synth/mixture.py` (numpy-free) that `composition()` uses when set.

**Tech Stack:** Python, numpy, scipy.optimize.nnls (tool side only), pytest.

**Spec:** `docs/archive/specs/2026-12-20-mixture-break-detector-design.md`

## Global Constraints
- `sound/` stays numpy-free in `mixture.py`; no sample audio committed; PR #18 stays unmerged.
- Commit and push after each task; messages end with `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`.
- Segment minimum length 6 notes; ranks are integer harmonics of the 8' key.

## Review Focus
- A mixture with no breaks: one segment, not spurious ones.
- Recordings with gaps in the note range (missing MIDI notes): segments by note number, not by index.
- Per-note level jitter of +-6 dB must not create breaks.
- A stop with a single recorded octave: does not crash; one segment.
- `composition()` for a note outside every segment: nearest segment.

---

### Task 1: Segment table in the engine

**Files:** Modify `sound/synth/mixture.py`; Test `tests/sound/test_synth_mixture.py`

**Interfaces:**
- Produces: `BREAKS: tuple[tuple[int, tuple[int, ...]], ...] = ()` (first note of segment, ranks) sorted by note; `composition()` returns the ranks of the last segment whose first note <= `note` (the first segment for lower notes) when `BREAKS` is non-empty and the ranks length equals `choruses`, else the existing formula.

- [ ] Step 1: tests `test_breaks_table_used` (monkeypatch `BREAKS=((36,(4,6,8,12)),(48,(3,4,6,8)),(60,(2,3,4,6)))`; assert composition at 36, 47, 48, 59, 60, 90 and at 20 equal the first segment), `test_breaks_ignored_when_chorus_count_differs`, `test_empty_breaks_keeps_formula`.
- [ ] Step 2: run `python -m pytest tests/sound/test_synth_mixture.py -q`; Expected: new tests FAIL.
- [ ] Step 3: implement in `composition` (bisect over first notes).
- [ ] Step 4: run the same; Expected: all PASS. Commit.

### Task 2: Strength map

**Files:** Create `tools/voice_fit/breaks.py`; Test `tests/tools/test_voice_fit_breaks.py`

**Interfaces:**
- Produces: `strength_map(samples: list[Sample]) -> tuple[np.ndarray, np.ndarray]` returning (notes sorted ascending, map of shape (n_notes, 32) in dB relative to each note's strongest harmonic; harmonics above the note's taper limit (f0*h > 0.4*rate) are NaN). Harmonics are those of the 8' key (f0/4 for 2' named pitch, as `render.analysis_f0`).
- Consumes: `metric.avg_spectrum(x, rate, f0, harmonics)`, `render.analysis_f0`.

- [ ] Step 1: test `test_map_shape_and_nan_above_taper` with a synthetic Sample made of harmonics 4,6,8 at known levels (build a signal directly; assert shape (n,32), peaks at columns 3,5,7 within 1 dB of 0 for the strongest, NaN beyond the limit) and `test_map_sorted_by_note_with_gaps`.
- [ ] Step 2: run; Expected FAIL (module missing).
- [ ] Step 3: implement. Step 4: run; Expected PASS. Commit.

### Task 3: Change-point segmentation

**Files:** Modify `tools/voice_fit/breaks.py`; Test same file.

**Interfaces:**
- Produces: `segment(notes: np.ndarray, dbmap: np.ndarray, min_len: int = 6, penalty: float | None = None) -> list[tuple[int, int]]` returning (first note, last note) per segment. Cost of a segment = sum over notes of squared distance to the segment's nan-aware median profile after subtracting each row's mean over valid columns; dynamic programming over note positions; `penalty=None` picks it as 2x the median per-row residual energy of a single-segment fit times `log(n_notes)` (BIC-like), stated in the docstring.

- [ ] Step 1: tests on synthetic maps: `test_three_known_breaks_found` (rows built from rank sets (4,6,8,12),(3,4,6,8),(2,3,4,6),(1,2,3,4) with breaks at 48, 60, 84, +-6 dB row jitter, seed fixed; breaks recovered within 1 note), `test_no_break_gives_one_segment`, `test_gap_in_notes_uses_note_numbers`, `test_single_octave_one_segment`, `test_min_len_respected`.
- [ ] Step 2: run; Expected FAIL. Step 3: implement. Step 4: run; Expected PASS. Commit.

### Task 4: Ranks per segment

**Files:** Modify `tools/voice_fit/breaks.py`; Test same.

**Interfaces:**
- Produces: `segment_ranks(notes, dbmap, span: tuple[int, int], max_rank: int = 32, keep: float = 0.25) -> tuple[int, ...]`: pooled median power profile of the segment, NNLS over columns `rank r` = comb of harmonics that are multiples of r weighted `(h/r)**-3`, keep ranks whose amplitude >= `keep` of the strongest, return sorted harmonic numbers; then `Segment(first, last, ranks)` dataclass and `detect(samples) -> list[Segment]` combining Tasks 2-4.

- [ ] Step 1: tests `test_ranks_exact_on_synthetic` (each of the four sets above recovered exactly with jitter), `test_detect_end_to_end_on_rendered_mixtures` (marked `slow`: render through `render.render_note` mixtures with `mixture.BREAKS` patched to the known layout, run `detect`, assert breaks within 1 note and ranks exact).
- [ ] Step 2: run; Expected FAIL. Step 3: implement. Step 4: run; Expected PASS (non-slow), run `-m slow` for the e2e one. Commit.

### Task 5: CLI, result file, patch

**Files:** Modify `tools/voice_fit/__main__.py`, `tools/voice_fit/report.py`; Test `tests/tools/test_voice_fit_breaks.py`.

**Interfaces:**
- Produces: command `python -m tools.voice_fit mixture-breaks --type mixture` writing `renders/fit/mixture-breaks.json` (list of `{first,last,ranks}`) and `renders/fit/mixture-breaks.patch`; `write_breaks_patch(segments, out) -> Path` rewriting the `BREAKS = (...)` line of `mixture.py` (same span technique as `write_patch`); prints a comparison with the formula-based `composition()` per segment.

- [ ] Step 1: tests `test_breaks_patch_applies_and_roundtrips` (patch a copy of mixture.py, import, assert `BREAKS`), `test_cli_help_lists_mixture_breaks`.
- [ ] Step 2: run; Expected FAIL. Step 3: implement. Step 4: run; Expected PASS. Commit.

### Task 6: Real recording and docs

**Files:** Modify `sound/README.md` ("Voice fitting" section), `CLAUDE.md` command line.

- [ ] Step 1: run `python -m tools.voice_fit mixture-breaks --type mixture`; read the segments; Expected: breaks near 48/60/84 or a report of where they differ.
- [ ] Step 2: if plausible, apply the patch, update `test_iv_two_foot_composition_and_break` expectations and the spectra fixture if affected, run `python -m pytest tests/sound tests/tools -q -m "not slow"`; Expected all pass.
- [ ] Step 3: document the command and the `BREAKS` table; commit and push.
