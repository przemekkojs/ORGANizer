# Stage 6: resume file

## Done: stage 6 is finished
- Owner approved the design (2026-12-25): no LCD; bass/melody couplers for every keyboard pair,
  in their own colours; audio recording streams to disk. Spec and plan updated.
- Task 1 divisionals (tests/test_divisionals.py).
- Task 2 bass/melody couplers, Task 3 transposer, Task 4 MIDI recorder
  (tests/test_bass_melody_couplers.py, test_transposer.py, test_recorder.py).
- Task 5 audio recording (tests/sound/test_recording.py, tests/test_recorder.py).
- Self-review and full `python -m pytest`: 3083 passed, 8 skipped (2026-12-25).

## Not checked
Real Hauptwerk (channel 13 mirroring), recording from a real audio device, the new buttons and
coupler colours on screen (tests run offscreen), playback timing by ear.

## Remaining / next step
Nothing in this branch. Merging is the owner's call (not merged, not pushed).

## Open decisions
None.

## How to resume
Branch `claude/confident-boyd-4cffdb`. Read the plan
`2026-12-24-stage-6-playing-aids.md` and its spec; rulings are listed here.
Build the engine with `python tools/build_engine.py`. Do not merge or push.

## Rulings
- Task 1: profile VERSION 11; divisional buttons also follow "Set" (shared with Combinations).
- Bass/melody couplers: channel 13 notes 0..71 (Hauptwerk would have to mirror them).
- Transposer: poly aftertouch is not transposed; cleared by Panic and another profile.
- Recorder: registers come from a diff on the 30 ms poll (works without a host); tremolos are
  stored as channel 13 notes 72..77 inside the take only. Cancelling the save dialog drops the take.
- Audio: recording stops with a message on a sample-rate change or past 4 GB; Panic does not stop it.
- Crowded instruments: bass/melody add 2 couplers per keyboard pair, so the Console can scroll
  (5 keyboards, narrow window). Self-review only (no fresh reviewer agent).
