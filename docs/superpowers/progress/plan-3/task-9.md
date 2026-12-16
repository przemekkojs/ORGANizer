# Task 9: scan and import preview
Status: done, review approved. Commit: 776e2d8
Files: voicelib/{source,preview}.py, voicelib/odf/schema.py, tests/voicelib/test_preview.py
Decisions: known-ignored letter list; code `uncompacted`; absolute or `..` sample paths rejected.
Tests: tests/voicelib 333 passed; all 11 installed sets: stops and tuning match.
Deviation: the plan's RAM column counted whole attack files; the preview trims at the loop end (St. Maximin Ext 4.11 not 4.58 GiB). T11 uses trimmed values.
Next tasks: unknown tuning carries a4_hz=440 as a placeholder; never retune from it.
