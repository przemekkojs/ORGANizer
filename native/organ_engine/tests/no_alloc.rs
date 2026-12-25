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
            (BusParam::LowShelf, 4.0),
            (BusParam::HighShelf, -4.0),
            (BusParam::Delay, 8.0),
            (BusParam::Send, 1.5),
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
            release_limit_ms: 0.0,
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
fn render_does_not_allocate_with_param_changes() {
    let _serial = SERIAL.lock().unwrap_or_else(|e| e.into_inner());
    let engine = Engine::new(EngineConfig {
        sample_rate: 48000,
        max_polyphony: 64,
        threads: 1,
        seed: 3,
    });
    let id = engine.add_source(sine(1)).unwrap();
    for h in 0..32u64 {
        engine.start(h, id, 0, StartParams { rate: 0.01, gain: 0.1, pan: 0.0, release_limit_ms: 0.0 });
    }
    let mut out = vec![0.0f32; 1024];
    engine.render(&mut out, 2);
    ALLOCS.store(0, Ordering::SeqCst);
    DEALLOCS.store(0, Ordering::SeqCst);
    engine.flush();
    for i in 0..200u32 {
        engine.set_param_block((i % 8) as u16, &[i as f32 * 0.01; 12], true);
        if i % 4 == 0 {
            COUNTING.store(true, Ordering::SeqCst);
            engine.render(&mut out, 2);
            COUNTING.store(false, Ordering::SeqCst);
        }
    }
    COUNTING.store(true, Ordering::SeqCst);
    for _ in 0..20 {
        engine.render(&mut out, 2);
    }
    COUNTING.store(false, Ordering::SeqCst);
    assert_eq!(DEALLOCS.load(Ordering::SeqCst), 0);
}

#[cfg(feature = "synth")]
#[test]
fn render_does_not_allocate_with_synth_sources() {
    use organ_engine::synth::*;
    let _serial = SERIAL.lock().unwrap_or_else(|e| e.into_inner());
    let engine = Engine::new(EngineConfig {
        sample_rate: 48000,
        max_polyphony: 400,
        threads: 4,
        seed: 5,
    });
    let mut tables = vec![0.0f32; SYNTH_BANDS * SYNTH_TABLE_LEN];
    for (i, t) in tables.iter_mut().enumerate() {
        *t = 0.2 * ((i % SYNTH_TABLE_LEN) as f32 * 0.01).sin();
    }
    let mut st = [0.0f32; STATIC_LEN];
    for b in 0..4 {
        st[S_TAU0 + b] = 0.01;
        st[S_OVER0 + b] = 0.5;
    }
    st[S_OVER_TAU] = 0.02;
    st[S_REL_TAU] = 0.05;
    st[S_CHIFF_GAIN] = 0.1;
    st[S_CHIFF_FREQ] = 800.0;
    st[S_CHIFF_Q] = 5.0;
    st[S_CHIFF_TAU] = 0.02;
    st[S_NOISE_GAIN] = 0.01;
    st[S_NOISE_FREQ] = 1200.0;
    st[S_NOISE_Q] = 1.5;
    st[S_PAN] = 0.4;
    st[S_DETUNE] = 2.0;
    st[S_DRIFT_RATE] = 0.5;
    st[S_DRIFT_PITCH] = 0.4;
    st[S_DRIFT_AMP] = 0.02;
    let id = engine
        .add_source(Arc::new(SynthSource::new(tables.into(), st, 1, 48000.0).unwrap()))
        .unwrap();
    engine.set_param_block(1, &[1.0, 1.0, 1.0, 1.0, 1.0, 0.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0], false);
    for h in 1..=300u64 {
        engine.start(h, id, (h % 4) as u8, StartParams { rate: 0.01, gain: 0.002, pan: 0.0, release_limit_ms: 0.0 });
    }
    let mut out = vec![0.0f32; 512 * 2];
    engine.render(&mut out, 2);
    engine.flush();
    ALLOCS.store(0, Ordering::SeqCst);
    DEALLOCS.store(0, Ordering::SeqCst);
    COUNTING.store(true, Ordering::SeqCst);
    for i in 0..60u32 {
        if i % 10 == 5 {
            for h in 1..=300u64 {
                if h % 3 == i as u64 % 3 {
                    engine.release(h);
                }
            }
        }
        engine.set_param_block(1, &[1.0, 0.5 + (i % 3) as f32 * 0.2, 1.0, 1.0, 1.0, 0.0, 1.0, 1.0, 1.0, 1.0, 1.0, (i % 2) as f32], true);
        engine.render(&mut out, 2);
    }
    COUNTING.store(false, Ordering::SeqCst);
    assert_eq!(ALLOCS.load(Ordering::SeqCst), 0);
    assert_eq!(DEALLOCS.load(Ordering::SeqCst), 0);
}

#[cfg(feature = "sampler")]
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
            loops: &[],
            release: if k == 2 { None } else { Some(&release) },
            short: &[],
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
        engine.start(h, ids[h as usize % 4], (h % 8) as u8, StartParams { rate, gain: 0.01, pan: 0.0, release_limit_ms: (h % 2) as f32 * 50.0 });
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
                engine.set_release_limit(h, 30.0);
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

#[test]
fn render_does_not_allocate_with_reverb() {
    let _serial = SERIAL.lock().unwrap_or_else(|e| e.into_inner());
    let engine = Engine::new(EngineConfig {
        sample_rate: 48000,
        max_polyphony: 64,
        threads: 1,
        seed: 3,
    });
    let id = engine.add_source(sine(1)).unwrap();
    for h in 1..=16u64 {
        engine.start(h, id, 0, StartParams { rate: 0.01, gain: 0.05, pan: 0.0, release_limit_ms: 0.0 });
    }
    let imp = |seed: u32| -> Vec<f32> {
        (0..30000)
            .map(|i| ((i as u32).wrapping_mul(seed) % 1000) as f32 * 1e-6)
            .collect()
    };
    engine.set_mix(1.0, 0.4);
    engine.set_reverb(&imp(7), &imp(11));
    let mut out = vec![0.0f32; 1024];
    // Everything built above is queued; the counted renders apply and use it,
    // swap to a second impulse (queued before each window) and switch off.
    for step in 0..3 {
        match step {
            1 => engine.set_reverb(&imp(13), &imp(17)),
            2 => engine.clear_reverb(),
            _ => {}
        }
        ALLOCS.store(0, Ordering::SeqCst);
        DEALLOCS.store(0, Ordering::SeqCst);
        COUNTING.store(true, Ordering::SeqCst);
        for _ in 0..40 {
            engine.render(&mut out, 2);
        }
        COUNTING.store(false, Ordering::SeqCst);
        assert_eq!(ALLOCS.load(Ordering::SeqCst), 0, "step {step}");
        assert_eq!(DEALLOCS.load(Ordering::SeqCst), 0, "step {step}");
    }
    engine.flush(); // retired convolvers are freed here, outside the window
}
