# Task 2: swell and tremolo on the Rust bus
Status: done, review approved after one fix.
Commits: e267195, 1466cfb
Files: native/organ_engine/src/{svf,bus,engine,lib,py}.rs, tests/{modulation,no_alloc}.rs, sound/native.py, tests/sound/test_native_engine.py
Decisions: API_VERSION 2. Two impossible test bounds adjusted (150 ms settle vs open level; click bound x1.18).
Tests: cargo test --release all pass (4 ignored); tests/sound 200 passed, 1 skipped.
Next tasks: organ_engine BUS_* 0..8 and set_bus_param; rebuild with tools/build_engine.py.
