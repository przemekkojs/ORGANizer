# Task 1: ParamTable
Status: done. API_VERSION 3.
Files: native/organ_engine/src/params.rs, source.rs (aux 16, BlockCtx.params, no longer Debug), command.rs, engine.rs, py.rs, tests/params.rs, no_alloc.rs; sound/native.py.
Decisions: `BlockCtx` lost `Debug` (ParamTable has none). `advance` copies cur->prev for the whole table each block (16 KB).
Tests: cargo test --release green; pytest tests/sound 224 passed.
Next: SynthSource reads ctx.params.get(block, idx) -> (prev, cur).
