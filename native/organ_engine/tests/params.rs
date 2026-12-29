//! Live parameter table: unit behaviour and through the engine.

use std::sync::Arc;

use organ_engine::params::{ParamTable, MAX_PARAM_BLOCKS, PARAM_BLOCK_LEN};
use organ_engine::source::{BlockCtx, ReleaseMode, Source, StartParams, VoiceState};
use organ_engine::table::TableSource;
use organ_engine::{Engine, EngineConfig};

const SR: u32 = 48000;

fn block(v0: f32) -> [f32; PARAM_BLOCK_LEN] {
    let mut b = [0.0; PARAM_BLOCK_LEN];
    b[0] = v0;
    b
}

#[test]
fn unglided_set_jumps() {
    let mut t = ParamTable::new();
    t.set(0, &block(0.7), false);
    assert_eq!(t.get(0, 0), (0.7, 0.7));
    t.advance(512, 48000.0);
    assert_eq!(t.get(0, 0), (0.7, 0.7));
}

#[test]
fn glided_set_reaches_target_in_about_five_time_constants() {
    let mut t = ParamTable::new();
    t.set(0, &block(1.0), false);
    t.set(0, &block(0.0), true);
    let mut elapsed = 0.0f32;
    let mut at10 = 0.0;
    let mut at100 = 1.0;
    while elapsed < 0.1 {
        t.advance(512, 48000.0);
        elapsed += 512.0 / 48000.0;
        if elapsed < 0.0107 && elapsed > 0.0105 {
            at10 = t.get(0, 0).1;
        }
        at100 = t.get(0, 0).1;
    }
    assert!(at10 > 0.3, "after ~10 ms: {at10}");
    assert!(at100 < 0.01, "after 100 ms: {at100}");
}

#[test]
fn settled_blocks_stop_moving() {
    let mut t = ParamTable::new();
    t.set(3, &block(1.0), true);
    assert_eq!(t.moving_len(), 1);
    for _ in 0..400 {
        t.advance(512, 48000.0);
    }
    assert_eq!(t.moving_len(), 0);
    assert_eq!(t.get(3, 0), (1.0, 1.0));
}

#[test]
fn out_of_range_block_reads_zero() {
    let mut t = ParamTable::new();
    t.set(MAX_PARAM_BLOCKS as u16, &block(1.0), false);
    assert_eq!(t.get(MAX_PARAM_BLOCKS as u16, 0), (0.0, 0.0));
    assert_eq!(t.get(0, PARAM_BLOCK_LEN), (0.0, 0.0));
}

/// Outputs the interpolated value of param (0, 0).
struct Probe;

impl Source for Probe {
    fn start(&self, _v: &mut VoiceState, _p: &StartParams, _random: f64) {}
    fn render(&self, _v: &mut VoiceState, ctx: &BlockCtx, l: &mut [f32], r: &mut [f32]) -> usize {
        let (prev, cur) = ctx.params.get(0, 0);
        let n = ctx.frames;
        for i in 0..n {
            let x = prev + (cur - prev) * (i + 1) as f32 / n as f32;
            l[i] = x;
            r[i] = x;
        }
        n
    }
    fn release_mode(&self) -> ReleaseMode {
        ReleaseMode::Source
    }
    fn bytes(&self) -> usize {
        4
    }
}

fn engine() -> Engine {
    Engine::new(EngineConfig {
        sample_rate: SR,
        max_polyphony: 16,
        threads: 1,
        seed: 1,
    })
}

fn render_mono(e: &Engine, frames: usize) -> Vec<f32> {
    let mut out = vec![0.0f32; frames * 2];
    e.render(&mut out, 2);
    out.chunks_exact(2).map(|f| f[0]).collect()
}

#[test]
fn glided_block_changes_have_no_steps() {
    let e = engine();
    let id = e.add_source(Arc::new(Probe)).unwrap();
    e.set_param_block(0, &[1.0], false);
    e.start(1, id, 0, StartParams { rate: 0.01, gain: 1.0, pan: 0.0, release_limit_ms: 0.0 });
    render_mono(&e, 512);
    e.set_param_block(0, &[0.0], true);
    let mut all = Vec::new();
    for _ in 0..40 {
        all.extend(render_mono(&e, 512));
    }
    // Within a block the step is (cur - prev) / frames; across blocks it is continuous.
    let max_step = all.windows(2).map(|w| (w[1] - w[0]).abs()).fold(0.0f32, f32::max);
    let k = 1.0 - (-512.0f32 / (0.02 * 48000.0)).exp();
    assert!(max_step <= k / 512.0 + 1e-6, "max step {max_step}");
    assert!(all[0] < 1.0 && all.last().unwrap().abs() < 1e-3);
}

#[test]
fn table_source_ignores_params() {
    let e = engine();
    let data: Box<[f32]> = (0..2048)
        .map(|i| (std::f64::consts::TAU * i as f64 / 2048.0).sin() as f32)
        .collect();
    let id = e.add_source(Arc::new(TableSource::new(data, 8.0, 60.0).unwrap())).unwrap();
    e.start(1, id, 0, StartParams { rate: 0.01, gain: 1.0, pan: 0.0, release_limit_ms: 0.0 });
    let a = render_mono(&e, 256);
    e.set_param_block(0, &[5.0; 16], false);
    let b = render_mono(&e, 256);
    assert!(a.iter().chain(&b).all(|v| v.abs() <= 1.0));
}

#[test]
fn param_block_271_is_accepted() {
    assert_eq!(MAX_PARAM_BLOCKS, 272);
    let mut t = ParamTable::new();
    t.set(271, &block(0.7), false);
    assert_eq!(t.get(271, 0), (0.7, 0.7));
    t.set(272, &block(0.7), false);
    assert_eq!(t.get(272, 0), (0.0, 0.0));
}
