# Task 2: SynthSource
Status: done. API_VERSION 4.
Files: native/organ_engine/src/synth.rs, py.rs (add_synth, SYNTH_* consts), tests/synth.rs, no_alloc.rs, parallel.rs; sound/native.py; tests/sound/test_native_engine.py.
Decisions: chiff-active flag lives in aux_i[1] (a flag in f32 bits would be denormal); band-pass SVF output is used raw (Q gain) as the plan says; steady-state test tolerance 3e-4 (linear interpolation of the 15th harmonic costs ~1.3e-4); chiff spectrum test uses the power centroid (a periodogram peak of narrow noise is too random).
Perf: 1000 instances, 512 frames, auto threads: p50 1446 us, p99 2478 us (23 % of period), max 6987 us.
Tests: cargo test --release green, pytest tests/sound 227 passed.
Next: Python synth package must match S_*/L_* indices in synth.rs exactly.
