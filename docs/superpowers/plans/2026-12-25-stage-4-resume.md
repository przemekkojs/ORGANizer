# Stage 4 (sample realism): resume file

Branch: `claude/sad-maxwell-c96545` (worktree `sad-maxwell-c96545`). Do not merge or push.

## Done

- Owner approved the recommendations (2026-12-25); design and plan rewritten to them.
- Task 1 (import): loops, `tremmed`, noise voices; `tests/voicelib` 575 passed (real sets included).
- Task 2 (several loops in the engine, `API_VERSION` 12): cargo tests and `tests/sound` 630 passed.
- Task 3 (recorded tremulant, LFO bypass): cargo tests and `tests/sound` 636 passed.
- Task 4 (noise role in the app, `ProfileStore.VERSION` 12): the app tests it touches passed (293).
- Task 5 (noise playback): `tests/sound` 649 passed, 5 skipped.
- Self-review of the branch (by the author, no separate reviewer): found and fixed two gaps (ZIP
  import did not extract tremulant recordings or noises; a lost recording was not reported).
- Final checks (2026-12-25): `cargo test` passed; full `python -m pytest` 3108 passed, 8 skipped.

## Remaining

Nothing in the plan. **Stage 4 is done**, not merged and not pushed.

Not checked by listening or on screen: any sound (tremulant recordings, loop switching, the three
noises and their levels), the "Noise role" menu, the two new import checkboxes, a real set imported
through the app, RAM use of a real set while playing.

## Next step

Owner's review and merge.

## Findings (installed sets, 2026-12-25)

- **No set has a noise stop.** Noises are ranks (blower, stop action, key action), reached by no
  stop or filtered out of one. The design's "noise stops are already importable as ordinary voices"
  is false here: without importing noise ranks there is nothing to give a role to.
- Key and stop noises often come as two ranks (press, release); in Erfurt the release rank has a
  blank looped attack and the sound is its release sample. Key noises have one pipe per key. A rank
  "Noises" can hold blower and ambient together.
- **No set has a repeat attack** (`min_ms_since_close`: 0 of about 70,000 attack records), none has
  velocity attacks.
- Tremmed ranks: Erfurt only (28 stops, 1696 keys), at most +1.6 GiB on 10.6 GiB (whole files,
  16-bit).
- Several loops: Caen and St. Maximin only (typically 3-6 per attack, up to 27); keeping up to 8
  costs +0.36 GiB on 13.2 GiB and +0.22 GiB on 6.9 GiB.
- Noise samples: 100-230 MiB per set, Erfurt 890 MiB (all perspectives; one perspective is less).
- StAnnesMoseley uses `.hbw` files (not readable).

## Open decisions (owner)

None.

## Notes for implementation

- Numbers taken: `ProfileStore.VERSION` 12 (stage 6 has 11), engine `API_VERSION` 12. At merge,
  regenerate `tests/golden/profile_tree.json`.
- The plan's "noise uses the first loaded key" fits blower and stop noise, not key noise (per key).

## Decisions taken while implementing

- The LFO bypass is a second sum per bus, not an extra bus.
- The tremulant option is only an import checkbox; the engine has no switch.
- All keys off (`ReleaseAll`) restarts the blower at once while its voice is drawn.
- "Import noises" ticks or unticks the noise rows of the preview.
- Choosing another library voice sets that voice's noise role; re-voicing the same one keeps yours.

## How to resume

Read this file, the plan and the design; `git log --oneline main..HEAD` shows what is committed.
Build the engine in this worktree with `python tools/build_engine.py` before running tests.
