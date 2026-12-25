# Stage 4 (sample realism): resume file

Branch: `claude/sad-maxwell-c96545` (worktree `sad-maxwell-c96545`). Do not merge or push.

## Done

- Design checked against `main` (`f151cd5`) and against the installed sample sets (read-only).
- No plan task started. No source file changed.

## Remaining

Plan `2026-12-24-stage-4-realism.md`, tasks 1-5, then `cargo test` and the full `python -m pytest`.

## Next step

Wait for the owner's answers to the open decisions; then update the design and the plan, and start
task 1.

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

1. Noise: import noise ranks as voices with an automatically proposed role, editable by hand
   (recommended), or roles by hand only as the design says.
2. "Import multiple attacks": the owner's decision of 2026-12-24 is in the design; no installed set
   has such data. Recommended: leave repeat attacks out of this stage.
3. Re-import of sets is needed to get the new data. Acceptable?
4. RAM cost above, with import checkboxes to leave the tremulant recordings (and noises) out.

## Notes for implementation

- Next free numbers: `ProfileStore.VERSION` 11, engine `API_VERSION` 12 (stage 6 or 5 may take the
  same; settle at merge).
- The plan's "noise uses the first loaded key" fits blower and stop noise, not key noise (per key).

## How to resume

Read this file, the plan and the design; `git log --oneline main..HEAD` shows what is committed.
Build the engine in this worktree with `python tools/build_engine.py` before running tests.
