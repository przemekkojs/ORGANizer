# Task 1: tuning and temperaments
Status: done, review approved.
Commits: 7517702
Files: sound/tuning.py, sound/frequency.py, tests/sound/test_tuning.py
Decisions: TEMPERAMENT_CENTS comes from voicelib.temperaments (C1); meantone test compares the exact value.
Tests: tests/sound + test_sound_entry 200 passed, 1 skipped.
Next tasks: sound.tuning.Tuning / EQUAL_440. Importing sound.frequency now also imports voicelib (no numpy).
