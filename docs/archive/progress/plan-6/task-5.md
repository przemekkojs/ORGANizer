Task 5: done. Worker (CompassJob/CompassDone, Recompute.extend, extension RAM, hook wired in worker.run), ImportSession.compass_job, preview column + rules, CompassDialog, LibraryDialog actions, MainWindow._library_voices_changed. COMPASS_EXTENSION = True.
Ruling: VoiceRow.compass = (first key, last key), the same value extend_voice sees as VoiceFile.compass (the plan said the keyboard's compass, which the .voice does not store); preview and extension therefore agree.
Ruling: extension RAM = voice RAM / keys x missing keys (the preview keeps no per-key ranges); an estimate.
Test builders: make_mini_set(principal_notes=, manual_top=) and fixture mini_set_short.
Full suite: only the 3 known failures.
