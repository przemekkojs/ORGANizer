//! Rendering on the worker pool through the public API.

use std::sync::Arc;
use std::time::{Duration, Instant};

use organ_engine::source::{BlockCtx, ReleaseMode, Source, StartParams, VoiceState};
use organ_engine::table::TableSource;
use organ_engine::{Engine, EngineConfig};

const SR: u32 = 48000;

fn engine(threads: usize, limit: u32) -> Engine {
    Engine::new(EngineConfig {
        sample_rate: SR,
        max_polyphony: limit,
        threads,
        seed: 7,
    })
}

/// One cycle of a 0.9-peak sine with `cycles` periods per table.
fn sine(cycles: usize, release_ms: f32) -> Arc<dyn Source> {
    let data: Box<[f32]> = (0..2048)
        .map(|i| 0.9 * (std::f64::consts::TAU * (cycles * i) as f64 / 2048.0).sin() as f32)
        .collect();
    Arc::new(TableSource::new(data, 8.0, release_ms).unwrap())
}

fn params(hz: f64, gain: f32, pan: f32) -> StartParams {
    StartParams {
        rate: hz / SR as f64,
        gain,
        pan,
    }
}

fn render_block(e: &Engine, frames: usize) -> Vec<f32> {
    let mut out = vec![0.0f32; frames * 2];
    e.render(&mut out, 2);
    out
}

/// Plays its own release: ends `aux_i[0]` frames after key up.
struct SelfReleasing;

impl Source for SelfReleasing {
    fn start(&self, _v: &mut VoiceState, _p: &StartParams, _random: f64) {}
    fn render(&self, v: &mut VoiceState, ctx: &BlockCtx, l: &mut [f32], r: &mut [f32]) -> usize {
        let mut n = ctx.frames;
        if v.released {
            n = n.min(v.aux_i[0] as usize);
            v.aux_i[0] -= n as u32;
        }
        l[..n].fill(0.01);
        r[..n].fill(0.01);
        n
    }
    fn release_mode(&self) -> ReleaseMode {
        ReleaseMode::Source
    }
    fn release(&self, v: &mut VoiceState) {
        v.released = true;
        v.aux_i[0] = 300;
    }
    fn bytes(&self) -> usize {
        0
    }
}

#[test]
fn parallel_render_matches_single_thread() {
    let single = engine(1, 2048);
    let parallel = engine(4, 2048);
    assert_eq!(single.stats().threads, 1);
    assert_eq!(parallel.stats().threads, 4);
    for e in [&single, &parallel] {
        let ids: Vec<_> = (1..=5)
            .map(|c| e.add_source(sine(c, 20.0)).unwrap())
            .collect();
        for h in 1..=1500u64 {
            let pan = ((h % 21) as f32 - 10.0) / 10.0;
            let hz = 55.0 + (h % 97) as f64 * 7.0;
            e.start(
                h,
                ids[h as usize % 5],
                (h % 6) as u8,
                params(hz, 0.002, pan),
            );
        }
    }
    let mut max_diff = 0.0f32;
    let mut peak = 0.0f32;
    for block in 0..20 {
        if block == 8 {
            // Some instances end inside the window, on whatever thread renders them.
            for e in [&single, &parallel] {
                for h in (1..=1500u64).step_by(3) {
                    e.release(h);
                }
            }
        }
        let a = render_block(&single, 512);
        let b = render_block(&parallel, 512);
        for (x, y) in a.iter().zip(&b) {
            max_diff = max_diff.max((x - y).abs());
            peak = peak.max(x.abs());
        }
    }
    assert!(peak > 0.01, "the test renders sound (peak {peak})");
    assert!(max_diff < 1e-5, "max |a-b| = {max_diff}");
    assert_eq!(single.stats().active, parallel.stats().active);
    assert_eq!(single.stats().active, 1000);
    assert!(parallel.debug_worker_jobs() > 0, "the workers took part");
    assert_eq!(single.debug_worker_jobs(), 0);
}

#[test]
fn parallel_render_frees_finished_slots_exactly_once() {
    let e = engine(4, 4096);
    let ramp = e.add_source(sine(1, 5.0)).unwrap();
    let own = e.add_source(Arc::new(SelfReleasing)).unwrap();
    for h in 1..=1000u64 {
        let id = if h % 2 == 0 { ramp } else { own };
        e.start(h, id, (h % 8) as u8, params(220.0, 0.001, 0.0));
    }
    render_block(&e, 512);
    assert_eq!(e.stats().active, 1000);
    for h in 1..=1000u64 {
        e.release(h);
    }
    let mut blocks = 0;
    while e.stats().active > 0 {
        render_block(&e, 512);
        blocks += 1;
        assert!(blocks < 10, "short releases end within a few blocks");
    }
    assert!(e.debug_worker_jobs() > 0, "the workers took part");
    // The handle map is empty: new instances (which reuse the freed slots)
    // are not touched by releases of the old handles.
    for h in 2001..=2200u64 {
        e.start(h, ramp, (h % 8) as u8, params(220.0, 0.001, 0.0));
    }
    render_block(&e, 512);
    assert_eq!(e.stats().active, 200);
    for h in 1..=1000u64 {
        e.release(h);
    }
    render_block(&e, 512);
    render_block(&e, 512);
    assert_eq!(e.stats().active, 200, "old handles release nothing");
    // Source refcounts are exact: both sources are collected once their
    // instances are gone, and not before.
    e.remove_source(own);
    render_block(&e, 512);
    e.flush();
    assert_eq!(e.stats().sources, 1);
    e.remove_source(ramp);
    render_block(&e, 512);
    assert_eq!(e.stats().active, 0);
    e.flush();
    assert_eq!(e.stats().sources, 0);
}

#[test]
fn below_threshold_runs_on_the_audio_thread_only() {
    let e = engine(4, 2048);
    let s = e.add_source(sine(1, 20.0)).unwrap();
    for h in 1..=10u64 {
        e.start(h, s, (h % 8) as u8, params(330.0, 0.01, 0.0));
    }
    for _ in 0..20 {
        render_block(&e, 512);
    }
    assert_eq!(e.stats().active, 10);
    assert_eq!(e.debug_worker_jobs(), 0);
    // The counter does count once there is enough work.
    for h in 11..=200u64 {
        e.start(h, s, (h % 8) as u8, params(330.0, 0.01, 0.0));
    }
    render_block(&e, 512);
    assert!(e.debug_worker_jobs() > 0);
}

#[test]
fn engine_drop_joins_workers() {
    let started = Instant::now();
    for _ in 0..20 {
        let e = engine(4, 2048);
        let s = e.add_source(sine(1, 20.0)).unwrap();
        for h in 1..=100u64 {
            e.start(h, s, 0, params(110.0, 0.001, 0.0));
        }
        render_block(&e, 512);
        assert_eq!(e.stats().threads, 4);
        drop(e);
    }
    assert!(
        started.elapsed() < Duration::from_secs(2),
        "took {:?}",
        started.elapsed()
    );
}

#[test]
#[ignore = "timing; run with --release -- --ignored --nocapture perf_2000"]
fn perf_2000_instances_512_frames() {
    let e = engine(0, 4096);
    let ids: Vec<_> = (1..=8)
        .map(|c| e.add_source(sine(c, 60.0)).unwrap())
        .collect();
    for h in 1..=2000u64 {
        let hz = 40.0 + (h % 61) as f64 * 13.0;
        e.start(
            h,
            ids[h as usize % 8],
            (h % 8) as u8,
            params(hz, 0.0005, 0.0),
        );
    }
    let mut out = vec![0.0f32; 512 * 2];
    for _ in 0..20 {
        e.render(&mut out, 2); // warm-up
    }
    let mut ns: Vec<u64> = Vec::with_capacity(2000);
    for _ in 0..2000 {
        e.render(&mut out, 2);
        ns.push(e.stats().render_ns_last);
    }
    assert_eq!(e.stats().active, 2000);
    ns.sort_unstable();
    let pct = |p: f64| ns[((ns.len() - 1) as f64 * p).round() as usize];
    println!(
        "perf_2000: threads={} p50={}ns p99={}ns max={}ns (period {}ns)",
        e.stats().threads,
        pct(0.5),
        pct(0.99),
        ns[ns.len() - 1],
        512u64 * 1_000_000_000 / SR as u64
    );
}
