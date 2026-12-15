//! The render path must neither allocate nor free.

use std::alloc::{GlobalAlloc, Layout, System};
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::Arc;

use organ_engine::source::{Source, StartParams};
use organ_engine::table::TableSource;
use organ_engine::{Engine, EngineConfig};

static COUNTING: AtomicBool = AtomicBool::new(false);
static ALLOCS: AtomicUsize = AtomicUsize::new(0);
static DEALLOCS: AtomicUsize = AtomicUsize::new(0);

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

#[test]
fn render_does_not_allocate_or_free() {
    let engine = Engine::new(EngineConfig {
        sample_rate: 48000,
        max_polyphony: 256,
        threads: 1,
        seed: 7,
    });
    let ids: Vec<_> = (1..=4)
        .map(|c| engine.add_source(sine(c)).unwrap())
        .collect();
    for h in 1..=300u64 {
        let params = StartParams {
            rate: 440.0 / 48000.0,
            gain: 0.01,
            pan: 0.0,
        };
        engine.start(h, ids[h as usize % 4], (h % 8) as u8, params);
    }
    for h in 1..=100u64 {
        engine.release(h * 3);
    }
    engine.remove_source(ids[0]);
    engine.release_all();
    let mut out = vec![0.0f32; 512 * 2];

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
}
