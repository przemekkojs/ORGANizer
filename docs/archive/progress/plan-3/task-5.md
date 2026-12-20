# Task 5: switch network walk
Status: done, review approved. Commit: 6bd87ef
Files: voicelib/organ/{switches,structure}.py, tests/voicelib/{test_switches,builders,conftest}.py
Decisions: walk_pallets is the default walker (switch_walker=None disables); huge-millisecond overflow fixed.
Tests: tests/voicelib 177 passed; installed Erfurt: 57/57 stops, 5374 files, build 1.1 s.
Next tasks: T10 extends make_switch_set with releases sharing a file with different ends.
