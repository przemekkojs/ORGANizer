# Stage 5, tasks 1-3: resume file

Plan: `2026-12-24-stage-5-easy-start.md`. Branch: `claude/awesome-sammet-364fbc` (not merged, not pushed).
Tasks 4-5 wait for stage 6 and are not part of this run.

## Decisions approved by the owner (2026-12-25)

- Host default is decided once at the first start and saved (`ui-settings.json` `use_external_host`);
  on when a configuration or a loopMIDI port exists. Switching in Preferences works at once.
- Templates Small (~12 voices), Medium (~22), Large (~36, with Positive); English names, synth mode,
  swell and tremolo on the Swell manual, a new profile each time (name gets a number if taken),
  button on the Instrument tab, keyboards without devices.
- Wizard: pick a template, lowest and highest key per keyboard (skip allowed), swell pedal (skip
  allowed), no transposing; both presses from one device and channel; a range overlapping another
  keyboard is asked again; cancel leaves nothing; while open nothing sounds or reaches the host.
  In the menu always; offered once at start when there is no profile.

## Done

- Task 1, optional host.
- Task 2, ready instruments.
- Task 3, setup wizard.

## Remaining

- Final review, full `python -m pytest`.

## Next step

Final review of `main..HEAD`, then the full suite.

## Open decisions

None.

## How to resume

Read this file and the plan, `git log main..HEAD`; the engine is built with
`python tools/build_engine.py`. Ledger: `.superpowers/sdd/2026-12-24-stage-5-easy-start/progress.md`.
