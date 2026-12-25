# Stage 7: resume file

Stopped on the owner's request on 2026-12-25, after task 1 of 4.

## Done
- Design approved by the owner (2026-12-25), see "Approved decisions".
- Task 1, the `synthesized` flag: `Voice.synthesized` (profile VERSION 13, saved only when true),
  `OrganService.set_voice_synthesized`, `synthesized` on `VoiceAdded` / `VoiceChanged`, the checkable
  "Synthesized" item in the voice menu (Sampler mode), no "Voice silent" mark for such a voice.
  Tests: `tests/test_synthesized_voice.py`.
- Tests run for task 1: the profile, sampler UI, voices panel, noise role and fit model files plus
  `tests/sound` (831 passed, 5 skipped, 3 outdated expectations failed); after updating those three
  (menu list, version tuple, golden profile hashes) their files passed (40 passed).

## Not checked
- Full `python -m pytest` and `cargo test`.
- Nothing looked at on screen or listened to (tests run offscreen).

## Current state of the app
The flag is stored and sent to the engine, but `sound/core.py` ignores it until task 2: in Sampler
mode a voice marked "Synthesized" still plays its samples (or is silent without one), and it has no
"Voice silent" mark. Do not merge before task 2.

## Remaining
1. **Task 2, hybrid core** (`sound/core.py`, `tests/sound/test_core_sampler.py` or `test_core.py`).
   Things stage 4 code would get wrong:
   - `_voice_added` / `_voice_changed` / `_sampler_voice_changed`: a synthesized voice needs a synth
     `Voice` (with correction and live block); toggling the flag swaps it and restarts its keys.
   - `_sample_of` / `flush_pending`: its samples stay out of the load job.
   - `_samples_loaded` replaces every non-silent voice without loaded samples with `SilentVoice`
     (skip synthesized voices).
   - `_status` would report "no-sample" for it (skip).
   - `_full_sync` must reset any new per-voice set.
2. **Task 3**, `organizer/services/character_match.py` + `tests/test_character_match.py`.
3. **Task 4**, `ui/dialogs/match_character_dialog.py`, menu item "Match to sample set..." for
   synthesized voices (the expected menu list in `tests/test_synthesized_voice.py` grows), then
   `CLAUDE.md`, full `python -m pytest`, `cargo test`, self-review.

## Approved decisions
- **Level (differs from the plan):** no `SAMPLER_GAIN_DB` on the synthesized voice. Fit's
  `volume_db` is already relative to the synth's `DEFAULT_GAIN`, so the extra -12 dB would break it.
- **Menu:** synthesized: Assign MIDI, Synthesized, Parameters..., Match to sample set...; "Sample
  voice..." and "Noise role" hidden. The sample reference stays stored but is not loaded. A voice
  with a noise role cannot be synthesized.
- **References:** 1-3 sampled voices of the profile (no synthesized, no noise voices), each fitted
  with its own type and footage, then averaged; one failed fit means nothing is applied.
- **Reference voicing (added to the plan):** add the reference's `sample.volume_db` to the measured
  volume; per-key offsets are ignored.
- **Strength 0-100 %, default 100:** scales the correction and volume/noise/attack from the parameter
  defaults; the timbre sliders go neutral at any strength; "Remove fit" (in the dialog) restores.
- **Stale results** (target or reference changed, profile switched) are dropped. "Fit..." in the voice
  edit dialog stays Synth mode only.
- **Success by ear:** if the matched stop does not fit clearly better, keep only tasks 1-2.

## How to resume
Branch `claude/nice-colden-2521d4`, worktree `.claude/worktrees/nice-colden-2521d4`. Read
`2026-12-24-stage-7-missing-voice.md`, its spec and this file. The engine is built in this worktree
(`python tools/build_engine.py --check`). Do not merge or push; do not update the user manual.
