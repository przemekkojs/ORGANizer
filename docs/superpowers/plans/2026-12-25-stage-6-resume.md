# Stage 6: resume file

## Done
- Owner approved the design (2026-12-25): no LCD; bass/melody couplers for every keyboard pair,
  in their own colours; audio recording streams to disk. Spec and plan updated.

- Task 1 divisionals (tests/test_divisionals.py).

## Remaining
Task 2 bass/melody couplers, Task 3 transposer, Task 4 MIDI recorder,
Task 5 audio recording, final review, full `python -m pytest`.

## Next step
Task 2.

## Open decisions
None.

## How to resume
Branch `claude/confident-boyd-4cffdb`. Read the plan
`2026-12-24-stage-6-playing-aids.md` and its spec; rulings are listed here.
Build the engine with `python tools/build_engine.py`. Do not merge or push.

## Rulings
- Task 1: profile VERSION 11; divisional buttons also follow "Set" (shared with Combinations).
