# Task 3: engine-side Python
Status: done, review approved.
Commits: c91d152
Files: sound/{expression,protocol,native_mixer,pipes,voice,core}.py, tests/sound/*
Decisions: a removed keyboard's bus is freed, reset and reused (not in plan).
Tests: tests/sound + test_sound_service + test_sound_entry 269 passed, 1 skipped.
Next tasks: TuningChanged, KeyboardModulation, ModulationChanged, FullSync(tuning, modulation, mode). Invalid tuning raises in the core: validate before sending.
