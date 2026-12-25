//! SampleSource behaviour: storage, interpolation, loop, aligned release.
//! Most tests drive the source directly (no envelope, no limiter).
#![cfg(feature = "sampler")]

use std::sync::Arc;

use organ_engine::sample::*;
use organ_engine::sample_mem::{force_lock_failure, LockOutcome};
use organ_engine::source::{BlockCtx, ReleaseMode, Source, StartParams, VoiceState};
use organ_engine::{Engine, EngineConfig};

const SR: f32 = 48000.0;
const TAU: f64 = std::f64::consts::TAU;

fn sine(n: usize, hz: f64, amp: f64, phase: f64) -> Vec<f32> {
    (0..n).map(|i| (amp * (TAU * hz * i as f64 / SR as f64 + phase).sin()) as f32).collect()
}

/// Release: flat for 50 ms, then an exponential decay with tau 0.3 s.
fn release_wave(n: usize, hz: f64, phase: f64) -> Vec<f32> {
    (0..n)
        .map(|i| {
            let t = i as f64 / SR as f64;
            let env = if t < 0.05 { 1.0 } else { (-(t - 0.05) / 0.3).exp() };
            (0.5 * env * (TAU * hz * t + phase).sin()) as f32
        })
        .collect()
}

fn parts<'a>(attack: &'a [f32], loop_range: Option<(usize, usize)>, release: Option<&'a [f32]>) -> SampleParts<'a> {
    SampleParts {
        channels: 1,
        attack,
        loop_range,
        loop_xfade: 0,
        loops: &[],
        release,
        short: &[],
        release_rate_mul: 1.0,
        release_xfade_ms: 30.0,
        period: None,
        storage: Storage::I24,
        lock: false,
    }
}

fn started(src: &SampleSource, rate: f64) -> VoiceState {
    let mut v = VoiceState::default();
    src.start(&mut v, &StartParams { rate, gain: 1.0, pan: 0.0, release_limit_ms: 0.0 }, 0.0);
    v
}

/// Renders `n` frames (left channel), in blocks of 256.
fn run(src: &SampleSource, v: &mut VoiceState, n: usize) -> Vec<f32> {
    let mut out = Vec::new();
    let (mut l, mut r) = (vec![0.0f32; 256], vec![0.0f32; 256]);
    while out.len() < n {
        let f = (n - out.len()).min(256);
        let ctx = BlockCtx { sample_rate: SR, frames: f, pitch: None, params: &*Box::leak(Box::new(organ_engine::params::ParamTable::new())) };
        let got = src.render(v, &ctx, &mut l, &mut r);
        out.extend_from_slice(&l[..got]);
        if got < f {
            break;
        }
    }
    out
}

fn max_step(x: &[f32]) -> f32 {
    x.windows(2).map(|w| (w[1] - w[0]).abs()).fold(0.0, f32::max)
}

fn rms(x: &[f32]) -> f64 {
    (x.iter().map(|&v| (v as f64).powi(2)).sum::<f64>() / x.len() as f64).sqrt()
}

#[test]
fn storage_round_trip_i16_and_i24() {
    let n = 2000;
    let ramp: Vec<f32> = (0..n).map(|i| -1.0 + 2.0 * i as f32 / (n - 1) as f32).collect();
    for (storage, tol) in [(Storage::I16, 1.0 / 32768.0), (Storage::I24, 1.0 / 8388608.0)] {
        let mut p = parts(&ramp, None, None);
        p.storage = storage;
        let (src, _) = build_sample(&p).unwrap();
        let mut v = started(&src, 1.0);
        let out = run(&src, &mut v, n + 10);
        assert_eq!(out.len(), n, "plays to its end");
        for (i, (a, b)) in out.iter().zip(&ramp).enumerate() {
            assert!((a - b).abs() <= tol * 1.01 + 1e-6, "{i}: {a} vs {b}");
        }
    }
}

#[test]
fn cubic_playback_of_a_sine_at_half_rate() {
    let a = sine(48000, 1000.0, 0.5, 0.0);
    let (src, _) = build_sample(&parts(&a, Some((0, 1920)), None)).unwrap();
    let mut v = started(&src, 0.5);
    let out = run(&src, &mut v, 4800);
    // The guard frame before frame 0 is a copy of frame 0 (plan), so skip the first half frame.
    for (i, &x) in out.iter().enumerate().skip(2) {
        if i % 3840 < 2 {
            continue; // a loop starting at frame 0 has no real frame before it
        }
        let want = 0.5 * (TAU * 500.0 * i as f64 / SR as f64).sin();
        assert!((x as f64 - want).abs() < 1e-3, "{i}: {x} vs {want}");
    }
}

#[test]
fn seamless_loop_has_no_step() {
    // 440 Hz, 11 cycles = 1200 frames exactly.
    let a = sine(1200, 440.0, 0.5, 0.0);
    let (src, _) = build_sample(&parts(&a, Some((0, 1200)), None)).unwrap();
    let mut v = started(&src, 1.0);
    let out = run(&src, &mut v, 3 * 1200);
    let limit = 1.05 * 0.5 * (TAU * 440.0 / SR as f64) as f32;
    assert!(max_step(&out) <= limit, "{} > {limit}", max_step(&out));
}

#[test]
fn loop_crossfade_bake_removes_a_discontinuity() {
    // Pre-roll 2000 frames, then a loop whose end is half a cycle off.
    let n = 4000;
    let a = sine(n, 440.0, 0.5, 0.0);
    let ls = 1200;
    let le = 1200 * 2 + 27; // a quarter cycle off: the wrap steps from ~0.5 to 0
    let seamless = 0.5 * (TAU * 440.0 / SR as f64) as f32;
    let (src0, _) = build_sample(&parts(&a, Some((ls, le)), None)).unwrap();
    let mut v = started(&src0, 1.0);
    let out0 = run(&src0, &mut v, le * 3);
    assert!(max_step(&out0[ls..]) > 0.3, "plain loop must click, got {}", max_step(&out0[ls..]));
    let mut p = parts(&a, Some((ls, le)), None);
    p.loop_xfade = 480;
    let (src1, _) = build_sample(&p).unwrap();
    let mut v = started(&src1, 1.0);
    let out1 = run(&src1, &mut v, le * 3);
    assert!(max_step(&out1[ls..]) <= 2.0 * seamless, "{} > {}", max_step(&out1[ls..]), 2.0 * seamless);
}

/// Attack 440 Hz (loop of whole cycles) and a release shifted by pi.
fn pair(align: bool) -> SampleSource {
    let attack = sine(12000, 440.0, 0.5, 0.0);
    let release = release_wave(48000, 440.0, std::f64::consts::PI);
    let mut p = parts(&attack, Some((0, 12000)), Some(&release));
    p.period = Some(SR / 440.0);
    let (src, _) = build_sample(&p).unwrap();
    if align {
        src
    } else {
        src.with_alignment_disabled()
    }
}

/// Windows of 1 ms: min rms over the sustain, and over every window after key up.
fn window_rms(x: &[f32]) -> Vec<f64> {
    x.chunks_exact(48).map(rms).collect()
}

fn dip_ratio(src: &SampleSource, keyup: usize) -> f64 {
    let mut v = started(src, 1.0);
    let sustain = run(src, &mut v, keyup);
    let base = window_rms(&sustain[keyup - 1200..]).into_iter().fold(f64::MAX, f64::min);
    src.release(&mut v);
    let after = run(src, &mut v, 1440);
    window_rms(&after).into_iter().fold(f64::MAX, f64::min) / base
}

#[test]
fn release_crossfade_has_no_dip_at_any_loop_position() {
    let aligned = pair(true);
    let plain = pair(false);
    let mut worst_plain = f64::MAX;
    for k in 0..16 {
        let t = 2400 + k * 7;
        let r = dip_ratio(&aligned, t);
        assert!(r >= 0.9, "key up {t}: ratio {r}");
        worst_plain = worst_plain.min(dip_ratio(&plain, t));
    }
    assert!(worst_plain < 0.5, "the test must be sensitive: worst unaligned ratio {worst_plain}");
}

#[test]
fn release_crossfade_has_no_click() {
    let aligned = pair(true);
    for k in 0..16 {
        let t = 2400 + k * 7;
        let mut v = started(&aligned, 1.0);
        let sustain = run(&aligned, &mut v, t);
        let base = max_step(&sustain[t - 1200..]);
        aligned.release(&mut v);
        let after = run(&aligned, &mut v, 1920);
        assert!(max_step(&after) <= 1.2 * base, "key up {t}: {} > {}", max_step(&after), 1.2 * base);
    }
}

#[test]
fn release_during_attack_before_the_loop_is_aligned() {
    let attack = sine(12000, 440.0, 0.5, 0.0);
    let release = release_wave(48000, 440.0, std::f64::consts::PI);
    let mut p = parts(&attack, Some((6000, 12000)), Some(&release));
    p.period = Some(SR / 440.0);
    let (src, _) = build_sample(&p).unwrap();
    // 10 ms: before the loop start.
    for t in [480usize, 487, 495, 503] {
        let mut v = started(&src, 1.0);
        let sustain = run(&src, &mut v, t);
        src.release(&mut v);
        let after = run(&src, &mut v, 1440);
        let base = window_rms(&sustain[t - 144..]).into_iter().fold(f64::MAX, f64::min);
        let worst = window_rms(&after).into_iter().fold(f64::MAX, f64::min) / base;
        assert!(worst >= 0.85, "key up {t}: {worst}");
    }
}

#[test]
fn mono_release_with_stereo_attack_is_duplicated() {
    let a = sine(4800, 440.0, 0.5, 0.0);
    let r = release_wave(4800, 440.0, 0.0);
    let a2 = to_channels(&a, 1, 2);
    let r2 = to_channels(&r, 1, 2);
    let mut p = parts(&a2, Some((0, 4800)), Some(&r2));
    p.channels = 2;
    let (src, _) = build_sample(&p).unwrap();
    let mut v = started(&src, 1.0);
    let (mut l, mut rr) = (vec![0.0f32; 4800], vec![0.0f32; 4800]);
    let ctx = BlockCtx { sample_rate: SR, frames: 100, pitch: None, params: &*Box::leak(Box::new(organ_engine::params::ParamTable::new())) };
    src.render(&mut v, &ctx, &mut l, &mut rr);
    src.release(&mut v);
    v.aux_i = [2, 0, 0, 0]; // RELEASE
    let ctx = BlockCtx { sample_rate: SR, frames: 1000, pitch: None, params: &*Box::leak(Box::new(organ_engine::params::ParamTable::new())) };
    src.render(&mut v, &ctx, &mut l, &mut rr);
    assert_eq!(&l[..1000], &rr[..1000]);
    assert!(rms(&l[..1000]) > 0.1);
}

#[test]
fn locked_flag_follows_the_lock_request() {
    let a = sine(1000, 440.0, 0.5, 0.0);
    let (_, out) = build_sample(&parts(&a, Some((0, 1000)), None)).unwrap();
    assert_eq!(out, LockOutcome::NotRequested);
    force_lock_failure(Some(5));
    let mut p = parts(&a, Some((0, 1000)), None);
    p.lock = true;
    let res = build_sample(&p);
    force_lock_failure(None);
    let (src, out) = res.unwrap();
    assert_eq!(out, LockOutcome::NotLocked(5));
    let mut v = started(&src, 1.0);
    assert!(rms(&run(&src, &mut v, 500)) > 0.1);
}

fn engine() -> Engine {
    Engine::new(EngineConfig { sample_rate: 48000, max_polyphony: 64, threads: 1, seed: 7 })
}

fn render_frames(e: &Engine, frames: usize) {
    let mut done = 0;
    while done < frames {
        let n = (frames - done).min(512);
        let mut out = vec![0.0f32; n * 2];
        e.render(&mut out, 2);
        done += n;
    }
}

fn play(e: &Engine, src: SampleSource) -> u64 {
    let id = e.add_source(Arc::new(src)).unwrap();
    e.start(1, id, 0, StartParams { rate: 1.0, gain: 1.0, pan: 0.0, release_limit_ms: 0.0 });
    1
}

#[test]
fn release_plays_to_its_end_then_frees_the_slot() {
    let a = sine(12000, 440.0, 0.5, 0.0);
    let r = release_wave(4800, 440.0, 0.0);
    let (src, _) = build_sample(&parts(&a, Some((0, 12000)), Some(&r))).unwrap();
    let e = engine();
    let h = play(&e, src);
    render_frames(&e, 2400);
    assert_eq!(e.stats().active, 1);
    e.release(h);
    render_frames(&e, 1440 + 4800 + 1024);
    assert_eq!(e.stats().active, 0);
}

#[test]
fn layer_without_release_ramps_out() {
    let a = sine(12000, 440.0, 0.5, 0.0);
    let (src, _) = build_sample(&parts(&a, Some((0, 12000)), None)).unwrap();
    assert_eq!(src.release_mode(), ReleaseMode::Ramp { ms: NO_RELEASE_FADE_MS });
    let e = engine();
    let h = play(&e, src);
    render_frames(&e, 2400);
    e.release(h);
    render_frames(&e, 4800 + 1024);
    assert_eq!(e.stats().active, 0);
}

#[test]
fn attack_without_loop_ends_while_held() {
    let a = sine(2400, 440.0, 0.5, 0.0);
    let (src, _) = build_sample(&parts(&a, None, None)).unwrap();
    let e = engine();
    play(&e, src);
    render_frames(&e, 2400 + 1024);
    assert_eq!(e.stats().active, 0);
}

#[test]
fn unpitched_layer_release_head_starts_at_zero_through_the_trait() {
    let a = sine(12000, 440.0, 0.5, 0.0);
    let r = release_wave(4800, 440.0, 0.0);
    let (src, _) = build_sample(&parts(&a, Some((0, 12000)), Some(&r))).unwrap();
    let mut v = started(&src, 1.0);
    run(&src, &mut v, 777);
    src.release(&mut v);
    assert_eq!(v.pos2, 0.0);
}

/// A constant loop and 1 s of constant release, so the output is the envelope.
fn long_release() -> SampleSource {
    let a = vec![0.25f32; 12000];
    let r = vec![0.25f32; 48000];
    build_sample(&parts(&a, Some((0, 12000)), Some(&r))).unwrap().0
}

fn limited(ms: f32) -> StartParams {
    StartParams { rate: 1.0, gain: 1.0, pan: 0.0, release_limit_ms: ms }
}

#[test]
fn set_release_limit_applies_to_a_held_voice_only() {
    let e = engine();
    let id = e.add_source(Arc::new(long_release())).unwrap();
    for h in 1..=3 {
        e.start(h, id, 0, limited(0.0));
    }
    render_frames(&e, 2048);
    e.set_release_limit(99, 50.0); // unknown: ignored
    e.set_release_limit(1, 100.0);
    e.set_release_limit(2, f32::NAN); // ignored
    e.release(1);
    e.release(2);
    e.release(3);
    e.set_release_limit(3, 100.0); // too late: 3 is releasing
    render_frames(&e, 4608);
    assert_eq!(e.stats().active, 3, "before the limit");
    render_frames(&e, 512);
    assert_eq!(e.stats().active, 2, "handle 1 ended and freed its slot");
    render_frames(&e, 24000);
    assert_eq!(e.stats().active, 2, "the others keep the full release");
    render_frames(&e, 24000);
    assert_eq!(e.stats().active, 0);
    assert_eq!(e.stats().rejected, 0);
}

#[test]
fn set_release_limit_zero_restores_the_full_release() {
    let e = engine();
    let id = e.add_source(Arc::new(long_release())).unwrap();
    e.start(1, id, 0, limited(50.0));
    render_frames(&e, 512);
    e.set_release_limit(1, 0.0);
    e.release(1);
    render_frames(&e, 24000);
    assert_eq!(e.stats().active, 1);
}

#[test]
fn a_key_released_again_during_the_fade_ends_both_cleanly() {
    let e = engine();
    let id = e.add_source(Arc::new(long_release())).unwrap();
    let mut left = Vec::new();
    let mut render = |frames: usize| {
        let mut out = vec![0.0f32; frames * 2];
        e.render(&mut out, 2);
        left.extend(out.chunks_exact(2).map(|f| f[0]));
        e.stats().active
    };
    e.start(1, id, 0, limited(100.0));
    render(960);
    e.release(1);
    render(3000); // 600 frames into the fade
    e.start(2, id, 0, limited(100.0));
    render(480);
    e.release(2);
    assert_eq!(render(1319), 2);
    assert_eq!(render(2), 1, "the first ends at its own limit");
    assert_eq!(render(3478), 1);
    assert_eq!(render(2), 0, "so does the second");
    render(1000);
    // No click: the steepest slope is the 1 ms attack.
    assert!(max_step(&left[96..]) <= 1.1 * 0.25 / 48.0, "{}", max_step(&left[96..]));
    assert!(left[left.len() - 500..].iter().all(|&x| x == 0.0));
}

/// Attack 0.5, short releases 0.125 (150 ms) and 0.25 (500 ms), long release 0.375.
fn by_hold(long_len: usize) -> SampleSource {
    let a = vec![0.5f32; 48000];
    let (s150, s500, long) = (vec![0.125f32; 4800], vec![0.25f32; 4800], vec![0.375f32; long_len]);
    let short = [
        ShortPart { max_hold_ms: 150.0, data: &s150, rate_mul: 1.0, xfade_ms: 10.0 },
        ShortPart { max_hold_ms: 500.0, data: &s500, rate_mul: 1.0, xfade_ms: 10.0 },
    ];
    let mut p = parts(&a, Some((0, 48000)), Some(&long));
    p.short = &short;
    build_sample(&p).unwrap().0
}

/// Holds for `ms`, releases and returns everything played after key up.
fn after_holding(src: &SampleSource, ms: usize, limit_ms: f32) -> Vec<f32> {
    let mut v = started(src, 1.0);
    v.release_limit_ms = limit_ms;
    run(src, &mut v, ms * 48);
    src.release(&mut v);
    run(src, &mut v, 100_000)
}

#[test]
fn the_release_is_chosen_by_the_held_time() {
    let src = by_hold(9600);
    for (ms, level, len) in [(100, 0.125, 4800), (300, 0.25, 4800), (2000, 0.375, 9600)] {
        let out = after_holding(&src, ms, 0.0);
        assert_eq!(out.len(), len, "held {ms} ms");
        assert!((out[2000] - level).abs() < 1e-5, "held {ms} ms: {}", out[2000]);
    }
}

#[test]
fn the_release_limit_applies_to_the_chosen_release() {
    let src = by_hold(48000);
    // 100 ms of short release fit in 200 ms; the 1 s long one is cut.
    assert_eq!(after_holding(&src, 100, 200.0).len(), 4800);
    assert_eq!(after_holding(&src, 2000, 200.0).len(), 9600);
}

#[test]
fn a_short_release_is_aligned_like_the_long_one() {
    let a = sine(48000, 440.0, 0.5, 0.0);
    let r = sine(9600, 440.0, 0.5, 1.9);
    let mut p = parts(&a, Some((0, 48000)), Some(&r));
    p.period = Some(SR / 440.0);
    let (long, _) = build_sample(&p).unwrap();
    let other = vec![0.0f32; 9600];
    let short = [ShortPart { max_hold_ms: 150.0, data: &r, rate_mul: 1.0, xfade_ms: 30.0 }];
    p.release = Some(&other);
    p.short = &short;
    let (chosen, _) = build_sample(&p).unwrap();
    assert_eq!(after_holding(&chosen, 101, 0.0), after_holding(&long, 101, 0.0));
}

fn looped<'a>(attack: &'a [f32], loops: &'a [(usize, usize, usize)]) -> SampleParts<'a> {
    let mut p = parts(attack, Some((loops[0].0, loops[0].1)), None);
    p.loop_xfade = loops[0].2;
    p.loops = loops;
    p
}

/// (output, loop indices seen) over `blocks` blocks of 256 frames.
fn visit(src: &SampleSource, random: f64, blocks: usize) -> (Vec<f32>, Vec<usize>) {
    let mut v = VoiceState::default();
    src.start(&mut v, &StartParams { rate: 1.0, gain: 1.0, pan: 0.0, release_limit_ms: 0.0 }, random);
    let (mut out, mut seen) = (Vec::new(), Vec::new());
    for _ in 0..blocks {
        out.extend(run(src, &mut v, 256));
        seen.push(v.aux[1] as usize);
    }
    (out, seen)
}

#[test]
fn one_listed_loop_plays_exactly_as_without_a_list() {
    let a = sine(9600, 437.0, 0.5, 0.3);
    let one = [(1000usize, 7000usize, 300usize)];
    let mut plain = parts(&a, Some((1000, 7000)), None);
    plain.loop_xfade = 300;
    let (plain, _) = build_sample(&plain).unwrap();
    let (listed, _) = build_sample(&looped(&a, &one)).unwrap();
    assert_eq!(visit(&plain, 0.7, 200).0, visit(&listed, 0.7, 200).0);
}

#[test]
fn both_of_two_loops_are_played() {
    let a = sine(9600, 440.0, 0.5, 0.0);
    let loops = [(1200usize, 4800usize, 100usize), (2400, 7200, 100)];
    let (src, _) = build_sample(&looped(&a, &loops)).unwrap();
    for random in [0.0, 0.4, 0.999] {
        let (out, seen) = visit(&src, random, 1400); // well past 100 passes
        assert!(seen.contains(&0) && seen.contains(&1), "random {random}");
        assert_eq!(out.len(), 1400 * 256);
    }
    assert_ne!(visit(&src, 0.1, 1400).1, visit(&src, 0.8, 1400).1);
}

#[test]
fn a_loop_switch_adds_no_step() {
    // 440 Hz repeats every 1200 frames, so these loops are in phase.
    let a = sine(9600, 440.0, 0.5, 0.0);
    for xfade in [0usize, 200] {
        let loops = [(1200usize, 4800usize, xfade), (2400, 7200, xfade), (3600, 8400, xfade)];
        let (src, _) = build_sample(&looped(&a, &loops)).unwrap();
        let out = visit(&src, 0.3, 1400).0;
        assert!(max_step(&out) <= max_step(&a) * 1.05, "xfade {xfade}: {}", max_step(&out));
    }
    // Out of phase, each loop's own crossfade hides its jump.
    let loops = [(1000usize, 4730usize, 500usize), (2300, 7111, 500)];
    let (src, _) = build_sample(&looped(&a, &loops)).unwrap();
    let out = visit(&src, 0.3, 1400).0;
    assert!(max_step(&out) <= max_step(&a) + 2.0 * 0.5 / 500.0 + 1e-4, "{}", max_step(&out));
}

#[test]
fn a_bad_loop_of_a_list_is_refused() {
    let a = sine(4800, 440.0, 0.5, 0.0);
    let loops = [(0usize, 4800usize, 0usize), (100, 4801, 0)];
    assert!(build_sample(&looped(&a, &loops)).is_err());
}
