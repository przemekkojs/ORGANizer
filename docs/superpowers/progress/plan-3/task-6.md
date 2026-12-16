# Task 6: temperaments
Status: done, review approved. Commit: 849c370
Files: voicelib/{temperament,temperaments}.py, tests/voicelib/test_temperament.py
Decisions: exact table lives in voicelib/temperaments.py (plan 2 imports it).
Tests: tests/voicelib 190 passed; all 21 installed files parse, St. Maximin matches its file.
Next tasks: reject non-finite or <= 0 PitchHz (done with T7).
