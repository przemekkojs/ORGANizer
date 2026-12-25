# Stage 7: resume file

## Done: all 4 tasks of stage 7 (2026-12-25)
- Design approved by the owner, see "Approved decisions".
- Task 1: `Voice.synthesized` (profile VERSION 13), menu item "Synthesized".
- Task 2: the sound core plays such a voice with the synth in Sampler mode.
- Task 3: `organizer/services/character_match.py`.
- Task 4: `MatchCharacterDialog`, menu item "Match to sample set...". `CLAUDE.md` updated.
- Self-review (no subagent). Full `python -m pytest`: 3222 passed, 8 skipped. `cargo test`: passed
  (6 tests are marked ignored). Smoke run: the real fit process on a synthetic test library, then the
  real engine playing the matched voice in Sampler mode (-38.6 dBFS RMS).

## Not checked
Listening (the success criterion), a match on a real sample set, the menu and dialog on screen
(tests run offscreen), loudness of an unmatched synthesized stop against samples.

## Remaining
Nothing in this branch. Merging is the owner's call (not merged, not pushed).
If the matched stop is not clearly better by ear than the unmatched one, remove tasks 3-4
(commits "stage 7, task 3" and "task 4") and keep the synthesized voice.

## Rulings
- The voice edit dialog (Synth mode) shows such a fit as "Fitted to character" (the plan's source).
- A measured value equal to the parameter default is not stored, so the name preset applies to it
  (same as the existing Fit).

## Approved decisions
- **Level (differs from the plan):** no `SAMPLER_GAIN_DB` on the synthesized voice: Fit's
  `volume_db` is already relative to the synth's `DEFAULT_GAIN`.
- **Menu:** synthesized: Assign MIDI, Synthesized, Parameters..., Match to sample set...; "Sample
  voice..." and "Noise role" hidden; the sample reference stays stored but is not loaded. A voice with
  a noise role cannot be synthesized.
- **References:** 1-3 sampled voices of the profile, each fitted with its own type and footage, then
  averaged; one failed fit means nothing is applied. The reference's `sample.volume_db` is added to
  the measured volume; per-key offsets are ignored.
- **Strength 0-100 %:** scales from the parameter defaults; timbre sliders go neutral at any strength;
  "Remove fit" restores.
- Stale results are dropped. "Fit..." stays Synth mode only.
