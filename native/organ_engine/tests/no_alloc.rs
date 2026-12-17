//! The render path must neither allocate nor free, on any thread.
//!
//! The allocator counts every thread (the workers included), so the tests in
//! this binary take `SERIAL` and never count at the same time.

use std::alloc::{GlobalAlloc, Layout, System};
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};

use organ_engine::source::{Source, StartParams};
use organ_engine::table::TableSource;
use organ_engine::{BusParam, Engine, EngineConfig};

static COUNTING: AtomicBool = AtomicBool::new(false);
static ALLOCS: AtomicUsize = AtomicUsize::new(0);
static DEALLOCS: AtomicUsize = AtomicUsize::new(0);
static SERIAL: Mutex<()> = Mutex::new(());

struct Counting;

// SAFETY: forwards to the system allocator; only counts.
unsafe impl GlobalAlloc for Counting {
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        if COUNTING.load(Ordering::Relaxed) {
            ALLOCS.fetch_add(1, Ordering::Relaxed);
        }
        System.alloc(layout)
    }

    unsafe fn dealloc(&self, ptr: *mut u8, layout: Layout) {
        if COUNTING.load(Ordering::Relaxed) {
            DEALLOCS.fetch_add(1, Ordering::Relaxed);
        }
        System.dealloc(ptr, layout)
    }
}

#[global_allocator]
static GLOBAL: Counting = Counting;

fn sine(cycles: usize) -> Arc<dyn Source> {
    let data: Box<[f32]> = (0..2048)
        .map(|i| 0.9 * (std::f64::consts::TAU * (cycles * i) as f64 / 2048.0).sin() as f32)
        .collect();
    Arc::new(TableSource::new(data, 8.0, 60.0).unwrap())
}

/// Starts `instances` (more than the limit, so some are stolen), releases a
/// third, removes one source and releases everything; then renders 50 blocks
/// of 512 while counting and checks nothing was allocated or freed.
fn check_render_does_not_allocate(
    threads: usize,
    instances: u64,
    limit: u32,
    modulate: bool,
) -> (usize, u64) {
    let _serial = SERIAL.lock().unwrap_or_else(|e| e.into_inner());
    let engine = Engine::new(EngineConfig {
        sample_rate: 48000,
        max_polyphony: limit,
        threads,
        seed: 7,
    });
    let ids: Vec<_> = (1..=4)
        .map(|c| engine.add_source(sine(c)).unwrap())
        .collect();
    if modulate {
        // Queued here, applied by the first counted render.
        let values = [
            (BusParam::Gain, 0.8),
            (BusParam::SwellGain, 0.5),
            (BusParam::SwellCutoff, 1500.0),
            (BusParam::SwellWet, 1.0),
            (BusParam::TremoloOn, 1.0),
            (BusParam::TremoloRate, 7.0),
            (BusParam::TremoloPitch, 25.0),
            (BusParam::TremoloAmp, 0.3),
            (BusParam::TremoloTone, 0.5),
        ];
        for bus in 0..8 {
            for (param, value) in values {
                engine.set_bus_param(bus, param, value);
            }
        }
    }
    for h in 1..=instances {
        let params = StartParams {
            rate: 440.0 / 48000.0,
            gain: 0.01,
            pan: 0.0,
        };
        engine.start(h, ids[h as usize % 4], (h % 8) as u8, params);
    }
    for h in 1..=instances / 3 {
        engine.release(h * 3);
    }
    engine.remove_source(ids[0]);
    engine.release_all();
    let mut out = vec![0.0f32; 512 * 2];

    ALLOCS.store(0, Ordering::SeqCst);
    DEALLOCS.store(0, Ordering::SeqCst);
    COUNTING.store(true, Ordering::SeqCst);
    for _ in 0..50 {
        engine.render(&mut out, 2);
    }
    COUNTING.store(false, Ordering::SeqCst);

    assert_eq!(ALLOCS.load(Ordering::SeqCst), 0);
    assert_eq!(DEALLOCS.load(Ordering::SeqCst), 0);
    let stats = engine.stats();
    assert_eq!(stats.active, 0, "everything was released");
    assert!(stats.stolen_total > 0, "the starts forced steals");
    engine.flush(); // garbage dropped here, outside the counted window
    assert_eq!(engine.stats().sources, 3);
    // The engine is dropped (workers joined) while `SERIAL` is still held.
    (engine.stats().threads, engine.debug_worker_jobs())
}

#[test]
fn render_does_not_allocate_or_free() {
    let (threads, _) = check_render_does_not_allocate(1, 300, 256, false);
    assert_eq!(threads, 1);
}

#[test]
fn render_does_not_allocate_with_workers() {
    let (threads, worker_jobs) = check_render_does_not_allocate(4, 600, 512, false);
    let expected = 4.min(organ_engine::pool::usable_cpus());
    assert_eq!(threads, expected);
    assert_eq!(worker_jobs > 0, expected > 1, "the workers rendered");
}

#[test]
fn render_does_not_allocate_with_swell_and_tremolo() {
    check_render_does_not_allocate(4, 300, 256, true);
}

#[test]
fn render_sample_sources_does_not_allocate_or_free() {
    use organ_engine::sample::{build_sample, SampleParts, Storage};
    let _serial = SERIAL.lock().unwrap_or_else(|e| e.into_inner());
    let engine = Engine::new(EngineConfig {
        sample_rate: 48000,
        max_polyphony: 512,
        threads: 4,
        seed: 7,
    });
    let wave = |n: usize, hz: f64| -> Vec<f32> {
        (0..n)
            .map(|i| (0.5 * (std::f64::consts::TAU * hz * i as f64 / 48000.0).sin()) as f32)
            .collect()
    };
    let mut ids = Vec::new();
    for (k, storage) in [Storage::I16, Storage::I24, Storage::I24, Storage::I16].into_iter().enumerate() {
        let attack = wave(6000, 440.0 + k as f64);
        let release = wave(3000, 440.0 + k as f64);
        let (src, _) = build_sample(&SampleParts {
            channels: 1,
            attack: &attack,
            loop_range: if k == 3 { None } else { Some((1000, 6000)) },
            loop_xfade: 200,
            release: if k == 2 { None } else { Some(&release) },
            release_rate_mul: 1.0,
            release_xfade_ms: 30.0,
            period: Some(48000.0 / (440.0 + k as f32)),
            storage,
            lock: false,
        })
        .unwrap();
        ids.push(engine.add_source(Arc::new(src)).unwrap());
    }
    for h in 1..=300u64 {
        let rate = 0.9 + (h % 21) as f64 * 0.01;
        engine.start(h, ids[h as usize % 4], (h % 8) as u8, StartParams { rate, gain: 0.01, pan: 0.0 });
    }
    let mut out = vec![0.0f32; 512 * 2];
    for _ in 0..4 {
        engine.render(&mut out, 2); // commands applied, instances running
    }
    ALLOCS.store(0, Ordering::SeqCst);
    DEALLOCS.store(0, Ordering::SeqCst);
    COUNTING.store(true, Ordering::SeqCst);
    for block in 0..80 {
        if block == 10 {
            for h in (1..=300u64).step_by(2) {
                engine.release(h); // 150 key ups inside the counted window
            }
        }
        if block == 40 {
            engine.release_all();
        }
        engine.render(&mut out, 2);
    }
    COUNTING.store(false, Ordering::SeqCst);
    assert_eq!(ALLOCS.load(Ordering::SeqCst), 0);
    assert_eq!(DEALLOCS.load(Ordering::SeqCst), 0);
    assert_eq!(engine.stats().active, 0, "everything ended");
    engine.flush();
}
