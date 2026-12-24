//! Single-threaded engine behaviour through the public API.

use std::sync::Arc;

use organ_engine::source::{BlockCtx, ReleaseMode, Source, SourceId, StartParams, VoiceState};
use organ_engine::table::TableSource;
use organ_engine::{BusParam, Engine, EngineConfig};

const SR: u32 = 48000;
const RATE_440: f64 = 440.0 / 48000.0;
/// 8 ms attack (and steal fade) at 48 kHz.
const RAMP_FRAMES: usize = 384;

fn engine(limit: u32) -> Engine {
    Engine::new(EngineConfig {
        sample_rate: SR,
        max_polyphony: limit,
        threads: 1,
        seed: 7,
    })
}

/// One cycle of a 0.9-peak sine (like `sound.pipes.additive_table({1: 1.0})`).
fn sine() -> Arc<dyn Source> {
    let data: Box<[f32]> = (0..2048)
        .map(|i| 0.9 * (std::f64::consts::TAU * i as f64 / 2048.0).sin() as f32)
        .collect();
    Arc::new(TableSource::new(data, 8.0, 60.0).unwrap())
}

fn params(rate: f64, gain: f32, pan: f32) -> StartParams {
    StartParams { rate, gain, pan, release_limit_ms: 0.0 }
}

/// Render `frames` stereo frames in buffers of 512; returns (L, R).
fn render(e: &Engine, frames: usize) -> (Vec<f32>, Vec<f32>) {
    let (mut l, mut r) = (Vec::with_capacity(frames), Vec::with_capacity(frames));
    let mut done = 0;
    while done < frames {
        let n = (frames - done).min(512);
        let mut out = vec![0.0f32; n * 2];
        e.render(&mut out, 2);
        for f in out.chunks_exact(2) {
            l.push(f[0]);
            r.push(f[1]);
        }
        done += n;
    }
    (l, r)
}

fn rms(x: &[f32]) -> f64 {
    (x.iter().map(|&v| (v as f64) * (v as f64)).sum::<f64>() / x.len() as f64).sqrt()
}

fn peak(x: &[f32]) -> f32 {
    x.iter().fold(0.0f32, |m, &v| m.max(v.abs()))
}

/// Outputs a constant and ignores `random` (so instances add up in phase).
struct ConstSource {
    value: f32,
}

impl Source for ConstSource {
    fn start(&self, _v: &mut VoiceState, _p: &StartParams, _random: f64) {}
    fn render(&self, _v: &mut VoiceState, ctx: &BlockCtx, l: &mut [f32], r: &mut [f32]) -> usize {
        l[..ctx.frames].fill(self.value);
        r[..ctx.frames].fill(self.value);
        ctx.frames
    }
    fn release_mode(&self) -> ReleaseMode {
        ReleaseMode::Ramp { ms: 60.0 }
    }
    fn bytes(&self) -> usize {
        4
    }
}

fn constant(value: f32) -> Arc<dyn Source> {
    Arc::new(ConstSource { value })
}

#[test]
fn single_table_440hz_peak_both_channels() {
    let e = engine(256);
    let s = e.add_source(sine()).unwrap();
    e.start(1, s, 0, params(RATE_440, 0.05, 0.0));
    render(&e, 4800);
    let (l, r) = render(&e, 48000);
    assert_eq!(l, r);
    // Goertzel magnitude per 1 Hz bin (48000 samples at 48 kHz).
    let magnitude = |f: usize| {
        let w = std::f64::consts::TAU * f as f64 / 48000.0;
        let c = 2.0 * w.cos();
        let (mut s1, mut s2) = (0.0f64, 0.0f64);
        for &x in &l {
            let s0 = x as f64 + c * s1 - s2;
            s2 = s1;
            s1 = s0;
        }
        s1 * s1 + s2 * s2 - c * s1 * s2
    };
    let best = (20..=1500)
        .max_by(|&a, &b| magnitude(a).partial_cmp(&magnitude(b)).unwrap())
        .unwrap();
    assert_eq!(best, 440);
}

#[test]
fn center_pan_is_unity_and_full_pan_silences_the_other_side() {
    let e = engine(256);
    let s = e.add_source(sine()).unwrap();
    e.start(1, s, 0, params(RATE_440, 0.05, 0.0));
    render(&e, 4800);
    let (l, r) = render(&e, 48000);
    let expected = 0.05 * 0.9 / 2f64.sqrt();
    assert!((rms(&l) - rms(&r)).abs() < 1e-9);
    assert!((rms(&l) / expected - 1.0).abs() < 0.02, "rms {}", rms(&l));

    let e = engine(256);
    let s = e.add_source(sine()).unwrap();
    e.start(1, s, 0, params(RATE_440, 0.05, 1.0));
    let (l, r) = render(&e, 9600);
    assert!(l.iter().all(|&x| x == 0.0));
    assert!(peak(&r) > 0.04);
}

#[test]
fn attack_ramps_from_zero() {
    let e = engine(256);
    let s = e.add_source(sine()).unwrap();
    e.start(1, s, 0, params(RATE_440, 0.05, 0.0));
    let (l, _) = render(&e, 512);
    assert!(
        l[0].abs() < 0.05 * 0.9 * (1.0 / RAMP_FRAMES as f32) + 1e-6,
        "{}",
        l[0]
    );
    // Full level only after the attack.
    assert!(peak(&l[..64]) < 0.05 * 0.9 * 0.2);
}

#[test]
fn release_frees_slot_after_release_time() {
    let e = engine(256);
    let s = e.add_source(sine()).unwrap();
    e.start(1, s, 0, params(RATE_440, 0.05, 0.0));
    render(&e, 4800);
    assert_eq!(e.stats().active, 1);
    e.release(1);
    let (l, _) = render(&e, 2880); // 60 ms
    assert!(peak(&l[..512]) > 0.01, "the release fades, it does not cut");
    let (l, r) = render(&e, organ_engine::BLOCK);
    assert_eq!(e.stats().active, 0);
    assert!(l.iter().chain(&r).all(|&x| x == 0.0));
}

#[test]
fn repress_during_release_sounds_two_instances() {
    let e = engine(256);
    let s = e.add_source(sine()).unwrap();
    e.start(1, s, 0, params(RATE_440, 0.05, 0.0));
    render(&e, 4800);
    e.release(1);
    e.start(2, s, 0, params(RATE_440, 0.05, 0.0));
    render(&e, 512);
    assert_eq!(e.stats().active, 2);
    render(&e, 4800);
    assert_eq!(e.stats().active, 1);
}

#[test]
fn polyphony_limit_counts_sounding_and_releasing_only() {
    let e = engine(4);
    let s = e.add_source(sine()).unwrap();
    for h in 1..=6 {
        e.start(h, s, 0, params(RATE_440, 0.05, 0.0));
    }
    render(&e, 512);
    let st = e.stats();
    assert_eq!(st.active, 4);
    assert_eq!(st.stolen_total, 2);
}

#[test]
fn steal_fade_has_no_click() {
    let e = engine(1);
    let s = e.add_source(sine()).unwrap();
    e.start(1, s, 0, params(RATE_440, 0.5, 0.0));
    render(&e, 4800);
    e.start(2, s, 0, params(RATE_440, 0.5, 0.0));
    let (l, _) = render(&e, organ_engine::BLOCK);
    let limit = 0.5 * 0.9 * std::f32::consts::TAU * 440.0 / 48000.0 + 0.5 / RAMP_FRAMES as f32;
    let max_step = l.windows(2).fold(0.0f32, |m, w| m.max((w[1] - w[0]).abs()));
    assert!(max_step < limit, "step {max_step} >= {limit}");
    assert_eq!(e.stats().stolen_total, 1);
    assert_eq!(e.stats().active, 1);
}

#[test]
fn master_scales_output() {
    let full = engine(256);
    let half = engine(256);
    half.set_master(0.5);
    for e in [&full, &half] {
        let s = e.add_source(sine()).unwrap();
        e.start(1, s, 0, params(RATE_440, 0.05, 0.0));
    }
    // Past the attack and the 10 ms master ramp.
    render(&full, 4800);
    render(&half, 4800);
    let (a, _) = render(&full, 9600);
    let (b, _) = render(&half, 9600);
    assert!((rms(&b) / rms(&a) - 0.5).abs() < 0.005);
    // Clamped to 0..=1.
    let loud = engine(256);
    loud.set_master(3.0);
    let s = loud.add_source(sine()).unwrap();
    loud.start(1, s, 0, params(RATE_440, 0.05, 0.0));
    render(&loud, 4800);
    let (c, _) = render(&loud, 9600);
    assert!((rms(&c) / rms(&a) - 1.0).abs() < 0.005);
}

#[test]
fn master_is_smoothed() {
    let e = engine(256);
    let s = e.add_source(constant(1.0)).unwrap();
    e.start(1, s, 0, params(1.0, 0.05, 0.0));
    let (l, _) = render(&e, 512);
    let level = l[511];
    assert!((level - 0.05).abs() < 1e-6);
    e.set_master(0.0);
    let (l, _) = render(&e, organ_engine::BLOCK);
    assert!((level - l[0]).abs() <= level / 480.0 + 1e-7);
    for w in l.windows(2) {
        assert!(
            (w[1] - w[0]).abs() <= level / 480.0 + 1e-7,
            "{} -> {}",
            w[0],
            w[1]
        );
    }
    assert!(l[..479].iter().all(|&x| x > 0.0));
    assert!(l[479..].iter().all(|&x| x == 0.0), "zero after 10 ms");
    // And back up, ramped too.
    e.set_master(1.0);
    let (l, _) = render(&e, organ_engine::BLOCK);
    assert!(l[0] <= level / 480.0 + 1e-7);
    for w in l.windows(2) {
        assert!((w[1] - w[0]).abs() <= level / 480.0 + 1e-7);
    }
    assert!(l[479..].iter().all(|&x| (x - level).abs() < 1e-7));
}

#[test]
fn limiter_keeps_peaks_below_threshold_and_counts_hits() {
    let e = engine(256);
    let s = e.add_source(constant(1.0)).unwrap();
    for h in 1..=40 {
        e.start(h, s, 0, params(1.0, 0.05, 0.0));
    }
    let (l, r) = render(&e, 4800);
    assert!(peak(&l) <= 0.891 + 1e-4 && peak(&r) <= 0.891 + 1e-4);
    assert!(peak(&l) > 0.85);
    assert!(e.stats().limiter_hits > 0);

    let e = engine(256);
    let s = e.add_source(constant(1.0)).unwrap();
    e.start(1, s, 0, params(1.0, 0.05, 0.0));
    let (l, _) = render(&e, 4800);
    assert!((peak(&l) - 0.05).abs() < 1e-6);
    assert_eq!(e.stats().limiter_hits, 0);
}

#[test]
fn non_finite_source_output_is_silenced() {
    let e = engine(256);
    let s = e.add_source(constant(f32::NAN)).unwrap();
    e.start(1, s, 0, params(1.0, 0.05, 0.0));
    let (l, r) = render(&e, 2048);
    assert!(l.iter().chain(&r).all(|&x| x == 0.0));
    assert!(e.stats().rejected > 0);
}

#[test]
fn remove_source_fades_players_and_returns_the_id() {
    let e = engine(256);
    let s = e.add_source(sine()).unwrap();
    let other = e.add_source(sine()).unwrap();
    assert_eq!(e.stats().sources, 2);
    e.start(1, s, 0, params(RATE_440, 0.05, 0.0));
    e.start(2, s, 0, params(RATE_440 * 2.0, 0.05, 0.0));
    render(&e, 4800);
    e.remove_source(s);
    let (l, _) = render(&e, RAMP_FRAMES);
    assert!(peak(&l[..32]) > 0.01, "the removal fades, it does not cut");
    let (l, r) = render(&e, organ_engine::BLOCK);
    assert!(l.iter().chain(&r).all(|&x| x == 0.0));
    assert_eq!(e.stats().active, 0);
    // A start on the removed id is rejected.
    let rejected = e.stats().rejected;
    e.start(3, s, 0, params(RATE_440, 0.05, 0.0));
    render(&e, 512);
    assert_eq!(e.stats().rejected, rejected + 1);
    assert_eq!(e.stats().active, 0);
    e.flush();
    assert_eq!(e.stats().sources, 1);
    let again = e.add_source(sine()).unwrap();
    assert_eq!(again, s);
    assert_ne!(again, other);
}

#[test]
fn commands_beyond_ring_capacity_are_kept_in_order() {
    let e = engine(256);
    let s = e.add_source(sine()).unwrap();
    for h in 1..=40_000u64 {
        e.start(h, s, (h % 8) as u8, params(RATE_440, 0.01, 0.0));
        e.release(h);
    }
    assert!(e.stats().backlog > 0);
    for _ in 0..100 {
        if e.stats().backlog == 0 {
            break;
        }
        render(&e, organ_engine::BLOCK);
        e.flush();
    }
    assert_eq!(e.stats().backlog, 0);
    render(&e, 9600); // longer than the release
    assert_eq!(e.stats().active, 0);
}

#[test]
fn bus_gain_is_smoothed() {
    let e = engine(256);
    let s = e.add_source(constant(1.0)).unwrap();
    e.start(1, s, 0, params(1.0, 0.05, 0.0));
    let (l, _) = render(&e, 512);
    let level = l[511];
    assert!((level - 0.05).abs() < 1e-6);
    e.set_bus_param(0, BusParam::Gain, 0.0);
    let (l, _) = render(&e, organ_engine::BLOCK);
    assert!((level - l[0]).abs() <= level / 480.0 + 1e-7);
    for w in l.windows(2) {
        assert!(
            (w[1] - w[0]).abs() <= level / 480.0 + 1e-7,
            "{} -> {}",
            w[0],
            w[1]
        );
    }
    // 480 frames of ramp, the last of them at 0.
    assert!(l[..479].iter().all(|&x| x > 0.0));
    assert!(l[479..].iter().all(|&x| x == 0.0), "zero after 10 ms");
    // Another bus is not affected.
    e.start(2, s, 1, params(1.0, 0.05, 0.0));
    let (l, _) = render(&e, 512);
    assert!((l[511] - 0.05).abs() < 1e-6);
}

#[test]
fn mono_output_is_the_average_of_left_and_right() {
    for pan in [-1.0f32, 1.0, 0.3] {
        let stereo = engine(256);
        let mono = engine(256);
        for e in [&stereo, &mono] {
            let s = e.add_source(sine()).unwrap();
            e.start(1, s, 0, params(RATE_440, 0.05, pan));
        }
        let (l, r) = render(&stereo, 2048);
        let mut m = vec![0.0f32; 2048];
        for chunk in m.chunks_mut(512) {
            mono.render(chunk, 1);
        }
        for i in 0..2048 {
            assert!((m[i] - 0.5 * (l[i] + r[i])).abs() < 1e-7);
        }
        if pan == 1.0 {
            assert!(m.iter().zip(&r).all(|(&a, &b)| a == 0.5 * b));
        }
        if pan == -1.0 {
            assert!(m.iter().zip(&l).all(|(&a, &b)| a == 0.5 * b));
        }
    }
}

#[test]
fn ftz_guard_flushes_subnormals() {
    use std::hint::black_box;
    let product = || black_box(1e-38f32) * black_box(1e-3f32);
    assert_ne!(product(), 0.0);
    {
        let _guard = organ_engine::denormal::FtzGuard::new();
        if cfg!(target_arch = "x86_64") {
            assert_eq!(product(), 0.0);
        }
    }
    assert_ne!(product(), 0.0, "the guard restores the previous mode");
}

#[test]
fn render_is_rejected_while_already_rendering() {
    let e = engine(256);
    let s = e.add_source(constant(1.0)).unwrap();
    e.start(1, s, 0, params(1.0, 0.05, 0.0));
    // SAFETY: no other thread renders.
    unsafe { e.debug_set_audio_busy(true) };
    let mut out = vec![1.0f32; 1024];
    e.render(&mut out, 2);
    assert!(out.iter().all(|&x| x == 0.0));
    assert_eq!(e.stats().rejected, 1);
    assert_eq!(e.stats().active, 0, "the commands were not drained");
    // SAFETY: as above.
    unsafe { e.debug_set_audio_busy(false) };
    e.render(&mut out, 2);
    assert_eq!(e.stats().active, 1);
    assert!(out.iter().any(|&x| x != 0.0));
}

#[test]
fn bad_starts_are_rejected_and_stats_report_sources() {
    let e = engine(256);
    let src = sine();
    let bytes = src.bytes() as u64;
    let s = e.add_source(src).unwrap();
    let st = e.stats();
    assert_eq!((st.sources, st.source_bytes, st.threads), (1, bytes, 1));
    e.start(0, s, 0, params(RATE_440, 0.05, 0.0)); // handle 0
    e.start(
        1,
        s,
        organ_engine::MAX_BUSES as u8,
        params(RATE_440, 0.05, 0.0),
    ); // bad bus
    e.start(2, SourceId(12345), 0, params(RATE_440, 0.05, 0.0)); // empty id
    render(&e, 512);
    let st = e.stats();
    assert_eq!(st.rejected, 3);
    assert_eq!(st.active, 0);
    assert!(st.render_ns_last > 0 && st.render_ns_max >= st.render_ns_last);
    assert_eq!(e.stats().render_ns_max, 0, "reset by the previous read");
}

#[test]
fn non_finite_start_params_are_rejected_and_do_not_silence_the_output() {
    let e = engine(256);
    let s = e.add_source(constant(1.0)).unwrap();
    e.start(1, s, 0, params(1.0, 0.05, 0.0));
    e.start(2, s, 0, params(f64::NAN, 0.05, 0.0));
    e.start(3, s, 0, params(f64::INFINITY, 0.05, 0.0));
    e.start(4, s, 0, params(1.0, f32::NAN, 0.0));
    e.start(5, s, 0, params(1.0, f32::INFINITY, 0.0));
    e.start(6, s, 0, params(1.0, 0.05, f32::NAN));
    e.start(7, s, 0, params(1.0, 0.05, f32::NEG_INFINITY));
    let mut out = vec![0.0f32; 1024];
    for _ in 0..4 {
        e.render(&mut out, 2);
    }
    let st = e.stats();
    assert_eq!(st.rejected, 6);
    assert_eq!(st.active, 1);
    assert!(out.iter().all(|x| x.is_finite()));
    assert!(
        out.iter().any(|&x| x != 0.0),
        "the good instance still sounds"
    );
}

#[test]
fn same_handle_restarted_replaces_the_old_instance() {
    let e = engine(256);
    let s = e.add_source(sine()).unwrap();
    e.start(1, s, 0, params(RATE_440, 0.05, 0.0));
    render(&e, 4800);
    e.start(1, s, 0, params(RATE_440, 0.05, 0.0));
    render(&e, 512);
    assert_eq!(e.stats().active, 1);
    e.release(1);
    render(&e, 4800);
    assert_eq!(e.stats().active, 0);
}

#[test]
fn release_all_and_sample_rate_change_keep_playing() {
    let e = engine(256);
    let s = e.add_source(sine()).unwrap();
    for h in 1..=3 {
        e.start(h, s, 0, params(RATE_440, 0.05, 0.0));
    }
    render(&e, 512);
    e.set_sample_rate(96000);
    let (l, _) = render(&e, 4800);
    assert_eq!(e.stats().active, 3, "instances keep playing");
    assert!(peak(&l[4000..]) > 0.0);
    e.release_all();
    // 60 ms at 96 kHz = 5760 frames.
    render(&e, 5000);
    assert_eq!(e.stats().active, 3);
    render(&e, 2000);
    assert_eq!(e.stats().active, 0);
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
        l[..n].fill(0.5);
        r[..n].fill(0.5);
        n
    }
    fn release_mode(&self) -> ReleaseMode {
        ReleaseMode::Source
    }
    fn release(&self, v: &mut VoiceState) {
        v.released = true;
        v.aux_i[0] = 700;
    }
    fn bytes(&self) -> usize {
        0
    }
}

#[test]
fn source_release_mode_keeps_envelope_until_the_source_ends() {
    let e = engine(256);
    let s = e.add_source(Arc::new(SelfReleasing)).unwrap();
    e.start(1, s, 0, params(1.0, 0.1, 0.0));
    render(&e, 512);
    e.release(1);
    let (l, _) = render(&e, 1024);
    assert!(l[..700].iter().all(|&x| (x - 0.05).abs() < 1e-7));
    assert!(l[700..].iter().all(|&x| x == 0.0));
    assert_eq!(e.stats().active, 0);
}

#[test]
fn full_pool_reuse_releases_the_reclaimed_slots_source() {
    // Limit MAX_POLYPHONY: one ring of starts sounds, the next steals them all
    // (the pool is then full of sounding + fading slots), and the third has to
    // reuse fading slots before their fade ends.
    let e = engine(organ_engine::MAX_POLYPHONY);
    let a = e.add_source(sine()).unwrap();
    let b = e.add_source(sine()).unwrap();
    let per_ring = organ_engine::command::COMMAND_CAPACITY as u64 - 1;
    let mut handle = 0;
    for source in [a, b, b] {
        for _ in 0..per_ring {
            handle += 1;
            e.start(handle, source, 0, params(RATE_440, 0.0001, 0.0));
        }
        e.flush();
        render(&e, 1); // stolen slots are still fading after one frame
    }
    assert_eq!(e.stats().active, organ_engine::MAX_POLYPHONY);
    render(&e, organ_engine::BLOCK);
    // Every slot of `a` has been stolen and freed (some by reuse): the source
    // is collected as soon as it is removed.
    e.remove_source(a);
    render(&e, 1);
    e.flush();
    assert_eq!(e.stats().sources, 1);
    // `b` too, after its instances end.
    e.remove_source(b);
    render(&e, organ_engine::BLOCK);
    e.flush();
    assert_eq!(e.stats().sources, 0);
    assert_eq!(e.stats().active, 0);
}

#[test]
fn garbage_ring_overflow_is_retried() {
    let e = engine(256);
    let tiny = || -> Arc<dyn Source> {
        Arc::new(TableSource::new(vec![0.0; 2].into(), 0.0, 0.0).unwrap())
    };
    let ids: Vec<_> = (0..5000).map(|_| e.add_source(tiny()).unwrap()).collect();
    for &id in &ids {
        e.remove_source(id);
    }
    render(&e, 64); // 4096 fit into the garbage ring; the rest wait
    e.flush();
    assert_eq!(e.stats().sources, 5000 - 4096);
    render(&e, 64);
    e.flush();
    assert_eq!(e.stats().sources, 0);
    let mut again: Vec<_> = (0..5000).map(|_| e.add_source(tiny()).unwrap().0).collect();
    again.sort_unstable();
    assert_eq!(again, (0..5000).collect::<Vec<u32>>(), "every id came back");
}

#[test]
fn output_peak_reports_the_loudest_block_before_the_limiter_and_resets() {
    // Constant 1.0 at gain 0.5 on one voice: the pre-limiter peak is 0.5.
    let e = engine(256);
    let s = e.add_source(constant(1.0)).unwrap();
    e.start(1, s, 0, params(1.0, 0.5, 0.0));
    let _ = render(&e, 4800);
    let peak_milli = e.stats().output_peak_milli;
    assert!((495..=505).contains(&peak_milli), "got {peak_milli}");
    // Read-and-reset: with nothing rendered since, the next read is 0.
    assert_eq!(e.stats().output_peak_milli, 0);

    // Over the limiter threshold the peak shows what the limiter had to catch.
    let e = engine(256);
    let s = e.add_source(constant(1.0)).unwrap();
    for h in 1..=40 {
        e.start(h, s, 0, params(1.0, 0.05, 0.0));
    }
    let _ = render(&e, 4800);
    assert!(e.stats().output_peak_milli > 891);
}
