# Task 2: definition reader
Status: done, review approved. Commit: 4acb09f
Files: voicelib/odf/{__init__,schema,reader}.py, tests/voicelib/{test_odf,builders}.py
Decisions: attack h/i are `highest_velocity`, `min_ms_since_close`; DOCTYPE check also covers long comments and UTF-16.
Tests: tests/voicelib 43 passed; all 11 installed definitions parse.
Next tasks: T9 needs a known-ignored letter list and must flag uncompacted files.
