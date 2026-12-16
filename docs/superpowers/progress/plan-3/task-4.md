# Task 4: organ structure
Status: done, review approved. Commit: 36060b5
Files: voicelib/organ/{__init__,model,structure}.py, voicelib/odf/schema.py, tests/voicelib/{test_structure,builders,conftest}.py
Decisions: TremulantWaveform fields added (not in the Reference); absent phase_align = False.
Tests: tests/voicelib 167 passed; installed sets match Reference stop counts (Erfurt 0 until Task 5).
Next tasks: mini-set loop is 3800 frames, so tones below ~110 Hz are quantised far off nominal (affects T7/T10 measurement tests).
