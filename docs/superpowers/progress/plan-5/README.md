# Plan 5 progress

| Task | Status |
|---|---|
| 1 Unassigned devices, v5 | done |
| 2 Tremolo rate to engine | done |
| 3 Import worker | done |
| 4 ImportSession | done |
| 5 Source picker | done |
| 6 Preview dialog | done |
| 7 Progress and report dialogs | done |
| 8 Instrument plan and profile creation | done |
| 9 Main-window flow | done |
| 10 Library dialog, docs | done |

Next step: final review, full test gate, PR.
Note: tests/test_engine_panel.py::test_rapid_restart_class_changes_apply_once_after_debounce is timing-flaky under a full run (passes alone).

Final: full suite 1879 passed, only the 3 known failures remained after fixing the Settings-menu test (new 'Sample library...' action). Self-review fix: MidiService.send_cc ignores unassigned devices (test added).

Review fixes (fresh Opus reviewer): create flow now confirms, releases old voices, reloads devices and resets combination state like the other profile switches; failed creation re-renders and restores state (also with no previous profile); preview dialog unblocks on failed/cancelled. Deferred minors: see PR comment.

Minors fixed after review: grace drains replies first, shutdown repairs, preview totals recompute after perspective change, pedal by name first, service rejects empty device for General Swell/Crescendo, worker closed before profile creation, source dialog shows all errors, numpy import-graph guard test. Not fixed: repair off the UI thread; dead idle worker -> "No preview" message.
