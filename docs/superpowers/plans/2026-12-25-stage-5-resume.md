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
- Full `python -m pytest`: 3069 passed, 8 skipped (26.5 min, engine built in this worktree).
- Final review: self-review only (no reviewer subagent).

## Remaining

Nothing in tasks 1-3. Merge and push are the owner's. Tasks 4-5 (Console widget, second window)
wait for stage 6.

## Not checked on hardware or on screen

- Real MIDI keyboards and a swell pedal with the wizard (tests use fake ports).
- Real loopMIDI: switching the external program off and on, and the first-start default.
- The app itself was not started: the startup offer of the wizard and the Preferences checkbox are
  covered by tests and offscreen renders of the dialogs only.
- The three instruments were not listened to (every stop builds its synth pipes).
- No Windows package was built (the spec already copies `organizer/assets`).

## Known small limits

- Switching the program off within 1 s of a change that waits for its mirror may time that change out.
- Devices heard by the wizard stay in the device list after Cancel (as with Learn).

## Decisions taken while implementing

- The host switch lives in the driver (`set_host_enabled`); the adapter is unchanged.
- Only `organizer.main` decides the default; an undecided setting counts as on elsewhere.
- `InstrumentPlan` gained `engine_mode` and `PlannedKeyboard.keyboard_input`; the import and the
  templates share `ProfilesPanel._create_profile_from_instrument`.
- `SetupWizard.choices()` instead of the plan's `result()` (`QDialog.result()` is the exit code).
- Input capture is a driver flag checked before device confirmation, not the message filter.

## Next step

Owner review, then merge. No `ProfileStore.VERSION` change.

## Open decisions

Code-signing certificate (design, not part of the tasks).

## How to resume

Read this file and the plan, `git log main..HEAD`; build the engine with `python tools/build_engine.py`.

## Tasks 4-5 (second run)

Branch: `claude/clever-ishizaka-780fe2` (from main de39279; not merged, not pushed).

Owner decisions (2026-12-25): the second window is the other half of the console; see the spec,
"Second console window". A screen-configuration screen is a later idea, not to be implemented.

- [x] Spec and plan updated.
- [x] Task 4, `ConsoleView` (435 console-related tests pass without edits).
- [x] Task 5, second window (View menu is last, so menu indexes stay; one menu-title test updated).
- [x] Full `python -m pytest`, `CLAUDE.md`.

How to resume: read the spec section and tasks 4-5 of the plan, `git log main..HEAD`,
`python tools/build_engine.py`.

Design notes for task 5 (decided while reading the code, not yet written):

- Split: left = `order[:n // 2]`, right = `order[n // 2:]`; odd n: all couplers left.
- The second window is a parentless top-level (so `window.findChild` does not see it); close it
  in `MainWindow.closeEvent`, keeping `open` saved.
- Registers toggles do not call `_console_refresh` (`_sync_voice_toggles`, `_sync_coupler_toggles`,
  `_sync_tremolo_toggles`, `_sync_controller_values`, `_refresh_non_ui`): schedule one coalesced
  refresh of the second view from these.
- `_render_all` must rebuild the second view (it replaces the `OrganState` its widgets hold).
- `_sync_combination_set_widgets` must cover the Set button of both views.

## Result of tasks 4-5

- Full `python -m pytest`: 3209 passed, 8 skipped (engine built in this worktree). `CLAUDE.md` updated.
- Self-review only (no reviewer subagent). Not merged, not pushed; nothing remains in the tasks.
- Not checked: a real second monitor (and another DPI scaling), the started application (offscreen
  renders only), F11/Esc by hand, reopening at start through `organizer.main`, MIDI hardware, a
  running sound engine, concert mode with the second window open, the other themes, the refresh cost
  of two consoles under heavy MIDI traffic, the Windows package.
- With the Large instrument at 1600x960 each half still scrolls (many couplers).
