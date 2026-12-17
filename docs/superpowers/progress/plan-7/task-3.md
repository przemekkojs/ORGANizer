# Task 3: Python synth package
Status: done.
Files: sound/synth/{__init__,layout,voicing,params,mixture,variation,pipe}.py; tests/sound/test_synth_{params,mixture,pipe}.py.
Decisions: chiff/noise static gains also scale with rank_gain (baked into tables for the tonal part, so mixtures do not get 4x noise); `clean_params` returns floats (choruses 4.0 == 4).
Tests: pytest tests/sound all green (275 passed).
Next: Task 4 wires SynthPipe into Voice/core/mixer; build blocks via live_block, `choruses_for`.
