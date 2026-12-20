# Task 7: Renderer, perf test, docs
Status: done.
Files: tools/render_synth.py, tests/sound/test_render_synth.py, tests/sound/test_synth_perf.py, .gitignore (renders/), CLAUDE.md, README.md, sound/README.md.
Decisions: the renderer discards a 0.5 s silent pre-roll so the bus glides (swell) settle before the first key; `core` got `voice_factory` for `--legacy`; frame count is exactly (hold+tail)*rate.
Perf (through Python, 1000 pipes, 512 frames): p50 2.253 ms, p99 3.970 ms (37 %), max 6.071 ms.
Tests: test_render_synth 6 passed; perf test passed with ORGANIZER_PERF=1.
Next: final review and gate.
