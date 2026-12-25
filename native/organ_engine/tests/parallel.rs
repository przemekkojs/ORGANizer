//! Rendering on the worker pool through the public API.

use std::sync::Arc;
use std::time::{Duration, Instant};

use organ_engine::pool::usable_cpus;
use organ_engine::source::{BlockCtx, ReleaseMode, Source, StartParams, VoiceState};
use organ_engine::table::TableSource;
use organ_engine::{Engine, EngineConfig};

const SR: u32 = 48000;

/// Render threads an engine asked for 4 actually runs (capped at the CPUs).
fn four_threads() -> usize {
    4.min(usable_cpus())
}

/// Whether the workers can be expected to take part at all.
fn has_workers() -> bool {
    four_threads() > 1
}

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
        release_limit_ms: 0.0,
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
    assert_eq!(parallel.stats().threads, four_threads());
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
    assert_eq!(
        parallel.debug_worker_jobs() > 0,
        has_workers(),
        "the workers took part"
    );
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
    assert_eq!(
        e.debug_worker_jobs() > 0,
        has_workers(),
        "the workers took part"
    );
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
    // The counter does count once there is enough work (and time for the
    // parked workers to wake before the audio thread has done it all).
    for h in 11..=1000u64 {
        e.start(h, s, (h % 8) as u8, params(330.0, 0.001, 0.0));
    }
    for _ in 0..10 {
        render_block(&e, 512);
    }
    assert_eq!(e.debug_worker_jobs() > 0, has_workers());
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
        assert_eq!(e.stats().threads, four_threads());
        drop(e);
    }
    assert!(
        started.elapsed() < Duration::from_secs(2),
        "took {:?}",
        started.elapsed()
    );
}

/// Render `blocks` of `frames` at the real block period (sleep most of it,
/// then spin to the deadline, like an audio callback), so the workers park
/// between blocks and every block pays the wake-up path. Returns the stats'
/// threads and render_ns p50, p99, max.
fn paced(threads: usize, instances: u64, frames: usize, blocks: usize) -> (usize, u64, u64, u64) {
    let e = engine(threads, 4096);
    let ids: Vec<_> = (1..=8)
        .map(|c| e.add_source(sine(c, 60.0)).unwrap())
        .collect();
    for h in 1..=instances {
        let hz = 40.0 + (h % 61) as f64 * 13.0;
        e.start(
            h,
            ids[h as usize % 8],
            (h % 8) as u8,
            params(hz, 0.0005, 0.0),
        );
    }
    let mut out = vec![0.0f32; frames * 2];
    for _ in 0..20 {
        e.render(&mut out, 2); // warm-up
    }
    let period = Duration::from_nanos(frames as u64 * 1_000_000_000 / SR as u64);
    let mut ns: Vec<u64> = Vec::with_capacity(blocks);
    let mut deadline = Instant::now();
    for _ in 0..blocks {
        deadline += period;
        let now = Instant::now();
        if deadline > now + Duration::from_millis(2) {
            std::thread::sleep(deadline - now - Duration::from_millis(2));
        }
        while Instant::now() < deadline {
            std::hint::spin_loop();
        }
        e.render(&mut out, 2);
        ns.push(e.stats().render_ns_last);
    }
    assert_eq!(e.stats().active as u64, instances);
    ns.sort_unstable();
    let pct = |p: f64| ns[((ns.len() - 1) as f64 * p).round() as usize];
    (e.stats().threads, pct(0.5), pct(0.99), ns[ns.len() - 1])
}

fn report(name: &str, instances: u64, frames: usize, blocks: usize) {
    let period = frames as u64 * 1_000_000_000 / SR as u64;
    for threads in [1, 0] {
        let (t, p50, p99, max) = paced(threads, instances, frames, blocks);
        println!(
            "{name}: instances={instances} frames={frames} threads={t} paced \
             p50={p50}ns p99={p99}ns max={max}ns (period {period}ns)"
        );
    }
}

#[test]
#[ignore = "timing; run with --release -- --ignored --nocapture perf_"]
fn perf_2000_instances_512_frames() {
    report("perf_2000", 2000, 512, 2000);
}

#[test]
#[ignore = "timing; run with --release -- --ignored --nocapture perf_"]
fn perf_200_instances_128_frames() {
    report("perf_200", 200, 128, 4000);
}

#[test]
#[ignore = "timing; run with --release -- --ignored --nocapture perf_"]
fn perf_threshold_instances_128_frames() {
    // Around PARALLEL_MIN_ACTIVE: is the pool worth waking for this little?
    for instances in [64, 96, 128] {
        report("perf_threshold", instances, 128, 4000);
    }
}

/// One CPU for the whole process (like `start /affinity 1` or a 1-vCPU VM):
/// engines start no workers, and a pool forced to have one still lets it run
/// (`run` yields while it waits). Changes the process affinity, so it is
/// ignored by default and must run alone.
#[cfg(windows)]
#[test]
#[ignore = "changes the process affinity; run alone with -- --ignored one_cpu"]
fn one_cpu_affinity_means_no_workers_and_no_stall() {
    use std::sync::atomic::{AtomicUsize, Ordering};
    use windows_sys::Win32::System::Threading::{
        GetCurrentProcess, GetProcessAffinityMask, SetProcessAffinityMask,
    };
    let (mut process, mut system) = (0usize, 0usize);
    // SAFETY: current-process pseudo-handle and valid out pointers.
    unsafe { GetProcessAffinityMask(GetCurrentProcess(), &mut process, &mut system) };
    // SAFETY: as above; the lowest CPU of the current mask.
    unsafe { SetProcessAffinityMask(GetCurrentProcess(), process & process.wrapping_neg()) };
    assert_eq!(usable_cpus(), 1);
    assert_eq!(engine(0, 256).stats().threads, 1);
    assert_eq!(engine(4, 256).stats().threads, 1);

    // The caller has "Pro Audio" priority, like a WASAPI callback, so a
    // worker on the same CPU runs only when the caller lets it.
    let task: Vec<u16> = "Pro Audio\0".encode_utf16().collect();
    let mut index = 0u32;
    // SAFETY: NUL-terminated name and a valid out pointer.
    let mmcss = unsafe {
        windows_sys::Win32::System::Threading::AvSetMmThreadCharacteristicsW(
            task.as_ptr(),
            &mut index,
        )
    };
    let mut pool = organ_engine::pool::WorkerPool::new(1);
    let entered = AtomicUsize::new(0);
    // The worker gets in, then has to wait 1 ms (blocked) before it can
    // finish: the caller must hand the CPU back while it waits for it.
    let job = |i: usize| {
        if i == 0 {
            while entered.load(Ordering::Acquire) == 0 {
                std::thread::yield_now();
            }
        } else {
            entered.store(1, Ordering::Release);
            std::thread::sleep(Duration::from_millis(1));
        }
    };
    let mut ns = Vec::new();
    for _ in 0..200 {
        std::thread::sleep(Duration::from_millis(5));
        entered.store(0, Ordering::Relaxed);
        let t = Instant::now();
        pool.run(&job);
        ns.push(t.elapsed().as_nanos() as u64);
    }
    drop(pool);
    if !mmcss.is_null() {
        // SAFETY: the handle set above, on this thread.
        unsafe { windows_sys::Win32::System::Threading::AvRevertMmThreadCharacteristics(mmcss) };
    }
    // SAFETY: restores the mask read above.
    unsafe { SetProcessAffinityMask(GetCurrentProcess(), process) };
    ns.sort_unstable();
    let (p50, p99, max) = (ns[100], ns[198], ns[199]);
    println!("one_cpu: 1 forced worker, 1 ms blocked share: p50={p50}ns p99={p99}ns max={max}ns");
    assert!(p99 < 20_000_000, "the caller is not stalled for a quantum");
}

#[cfg(feature = "synth")]
#[test]
fn parallel_synth_render_matches_single_thread() {
    use organ_engine::synth::*;
    let single = engine(1, 2048);
    let parallel = engine(4, 2048);
    let mut tables = vec![0.0f32; SYNTH_BANDS * SYNTH_TABLE_LEN];
    for (i, t) in tables.iter_mut().enumerate() {
        let b = i / SYNTH_TABLE_LEN;
        let k = i % SYNTH_TABLE_LEN;
        *t = 0.3 * (std::f64::consts::TAU * ((b + 1) * k) as f64 / SYNTH_TABLE_LEN as f64).sin() as f32;
    }
    let mut st = [0.0f32; STATIC_LEN];
    for b in 0..4 {
        st[S_TAU0 + b] = 0.01;
    }
    st[S_REL_TAU] = 0.02;
    st[S_OVER_TAU] = 0.02;
    st[S_NOISE_GAIN] = 0.01;
    st[S_NOISE_FREQ] = 900.0;
    st[S_NOISE_Q] = 2.0;
    st[S_PAN] = 0.5;
    st[S_DRIFT_RATE] = 0.4;
    st[S_DRIFT_PITCH] = 0.3;
    for e in [&single, &parallel] {
        let id = e
            .add_source(Arc::new(SynthSource::new(tables.clone().into(), st, 2, SR as f32).unwrap()))
            .unwrap();
        e.set_param_block(2, &[1.0, 1.0, 1.0, 1.0, 1.0, 0.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0], false);
        for h in 1..=800u64 {
            e.start(h, id, (h % 6) as u8, params(55.0 + (h % 97) as f64 * 7.0, 0.001, 0.0));
        }
    }
    let mut max_diff = 0.0f32;
    let mut peak = 0.0f32;
    for block in 0..20 {
        if block == 8 {
            for e in [&single, &parallel] {
                for h in (1..=800u64).step_by(3) {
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
    assert!(peak > 0.01, "peak {peak}");
    assert!(max_diff < 1e-5, "max |a-b| = {max_diff}");
}

#[cfg(feature = "sampler")]
#[test]
#[ignore = "timing; run with --release -- --ignored --nocapture perf_"]
fn perf_2000_sample_instances_with_mass_release() {
    use organ_engine::sample::{build_sample, SampleParts, Storage};
    let e = engine(0, 4096);
    let n = 96000usize;
    let mut ids = Vec::new();
    for s in 0..200 {
        let a: Vec<f32> = (0..n * 2)
            .map(|i| (0.3 * (std::f64::consts::TAU * (100.0 + s as f64) * (i / 2) as f64 / 48000.0).sin()) as f32)
            .collect();
        let r: Vec<f32> = a[..48000 * 2].to_vec();
        let (src, _) = build_sample(&SampleParts {
            channels: 2,
            attack: &a,
            loop_range: Some((24000, 96000)),
            loop_xfade: 0,
            loops: &[],
            release: Some(&r),
            short: &[],
            release_rate_mul: 1.0,
            release_xfade_ms: 30.0,
            period: Some(48000.0 / (100.0 + s as f32)),
            storage: Storage::I24,
            lock: false,
        })
        .unwrap();
        ids.push(e.add_source(Arc::new(src)).unwrap());
    }
    for h in 1..=2000u64 {
        let rate = 0.9 + (h % 21) as f64 * 0.01;
        e.start(h, ids[h as usize % 200], (h % 8) as u8, params(rate, 0.0005, 0.0));
    }
    let mut out = vec![0.0f32; 512 * 2];
    for _ in 0..20 {
        e.render(&mut out, 2);
    }
    let mut ns = Vec::new();
    for block in 0..2000 {
        if block == 1000 {
            e.release_all();
        }
        e.render(&mut out, 2);
        ns.push(e.stats().render_ns_last);
    }
    ns.sort_unstable();
    let pct = |p: f64| ns[((ns.len() - 1) as f64 * p).round() as usize];
    let period = 512u64 * 1_000_000_000 / 48000;
    println!("perf_sample: p50={}ns p99={}ns max={}ns (period {period}ns)", pct(0.5), pct(0.99), ns[ns.len() - 1]);
    assert!(pct(0.99) < period / 2, "p99 {} >= half the period", pct(0.99));
    assert!(ns[ns.len() - 1] < period, "max {} >= period", ns[ns.len() - 1]);
}
