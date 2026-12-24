//! Convolution reverb: the convolver itself and its place in the engine mix.

use std::sync::Arc;

use organ_engine::reverb::{Convolver, Reverb};
use organ_engine::source::{BlockCtx, ReleaseMode, Source, StartParams, VoiceState};
use organ_engine::{BusParam, Engine, EngineConfig, BLOCK};

const SR: u32 = 48000;

fn noise(n: usize, mut seed: u64) -> Vec<f32> {
    (0..n)
        .map(|_| {
            seed ^= seed << 13;
            seed ^= seed >> 7;
            seed ^= seed << 17;
            ((seed >> 40) as f32 / (1u64 << 24) as f32) - 0.5
        })
        .collect()
}

fn delta(len: usize, at: usize, gain: f32) -> Vec<f32> {
    let mut v = vec![0.0; len];
    v[at] = gain;
    v
}

/// Run `input` through a `Reverb` in odd-sized chunks; returns (L, R).
fn run(reverb: &mut Reverb, l: &[f32], r: &[f32]) -> (Vec<f32>, Vec<f32>) {
    let (mut ol, mut orr) = (vec![0.0; l.len()], vec![0.0; r.len()]);
    let mut at = 0;
    while at < l.len() {
        let n = (l.len() - at).min(300);
        reverb.process(
            &l[at..at + n],
            &r[at..at + n],
            &mut ol[at..at + n],
            &mut orr[at..at + n],
        );
        at += n;
    }
    (ol, orr)
}

#[test]
fn delta_impulse_returns_input_one_block_later() {
    let imp = Convolver::new(&delta(100, 0, 1.0), &delta(100, 0, 1.0)).unwrap();
    let mut reverb = Reverb::new(SR as f32);
    reverb.swap(Some(Box::new(imp)));
    let (xl, xr) = (noise(6000, 1), noise(6000, 2));
    let (yl, yr) = run(&mut reverb, &xl, &xr);
    for i in BLOCK..6000 {
        assert!((yl[i] - xl[i - BLOCK]).abs() < 1e-4, "L at {i}");
        assert!((yr[i] - xr[i - BLOCK]).abs() < 1e-4, "R at {i}");
    }
    assert!(yl[..BLOCK].iter().all(|&v| v == 0.0), "silent before the first block");
}

#[test]
fn delayed_impulse_across_partitions_delays_output() {
    // Delta at 1500 spans two partitions (BLOCK = 1024).
    let at = 1500;
    let imp = Convolver::new(&delta(2000, at, 0.5), &delta(2000, 10, 1.0)).unwrap();
    let mut reverb = Reverb::new(SR as f32);
    reverb.swap(Some(Box::new(imp)));
    let (xl, xr) = (noise(8000, 3), noise(8000, 4));
    let (yl, yr) = run(&mut reverb, &xl, &xr);
    for i in (BLOCK + at)..8000 {
        assert!((yl[i] - 0.5 * xl[i - BLOCK - at]).abs() < 1e-4, "L at {i}");
    }
    for i in (BLOCK + 10)..8000 {
        assert!((yr[i] - xr[i - BLOCK - 10]).abs() < 1e-4, "R at {i}");
    }
}

#[test]
fn swap_crossfades_without_jump() {
    let a = Convolver::new(&delta(100, 0, 1.0), &delta(100, 0, 1.0)).unwrap();
    let b = Convolver::new(&delta(100, 0, 0.25), &delta(100, 0, 0.25)).unwrap();
    let mut reverb = Reverb::new(SR as f32);
    reverb.swap(Some(Box::new(a)));
    let dc = vec![0.5f32; 20000];
    let (settled, _) = run(&mut reverb, &dc[..6000], &dc[..6000]);
    assert!((settled[5999] - 0.5).abs() < 1e-4);
    reverb.swap(Some(Box::new(b)));
    let (after, _) = run(&mut reverb, &dc[..10000], &dc[..10000]);
    let max_step = after.windows(2).map(|w| (w[1] - w[0]).abs()).fold(0.0, f32::max);
    assert!(max_step < 0.01, "step {max_step}");
    assert!((after[9999] - 0.125).abs() < 1e-3, "settles on the new impulse");
    assert!(reverb.take_finished().is_some(), "old convolver is handed back");
}

#[test]
fn empty_or_non_finite_impulse() {
    assert!(Convolver::new(&[], &[]).is_none());
    let imp = Convolver::new(&[f32::NAN, 1.0], &[f32::INFINITY]).unwrap();
    let mut reverb = Reverb::new(SR as f32);
    reverb.swap(Some(Box::new(imp)));
    let x = noise(3000, 5);
    let (yl, yr) = run(&mut reverb, &x, &x);
    assert!(yl.iter().chain(yr.iter()).all(|v| v.is_finite()));
}

// -- engine mix --------------------------------------------------------

struct ConstSource(f32);

impl Source for ConstSource {
    fn start(&self, _v: &mut VoiceState, _p: &StartParams, _random: f64) {}
    fn render(&self, _v: &mut VoiceState, ctx: &BlockCtx, l: &mut [f32], r: &mut [f32]) -> usize {
        l[..ctx.frames].fill(self.0);
        r[..ctx.frames].fill(self.0);
        ctx.frames
    }
    fn release_mode(&self) -> ReleaseMode {
        ReleaseMode::Ramp { ms: 60.0 }
    }
    fn bytes(&self) -> usize {
        4
    }
}

fn engine() -> Engine {
    let e = Engine::new(EngineConfig {
        sample_rate: SR,
        max_polyphony: 64,
        threads: 1,
        seed: 7,
    });
    let s = e.add_source(Arc::new(ConstSource(1.0))).unwrap();
    e.start(1, s, 0, StartParams { rate: 1.0, gain: 0.1, pan: 0.0, release_limit_ms: 0.0 });
    e
}

fn render(e: &Engine, frames: usize) -> Vec<f32> {
    let mut all = Vec::new();
    let mut done = 0;
    while done < frames {
        let n = (frames - done).min(512);
        let mut out = vec![0.0f32; n * 2];
        e.render(&mut out, 2);
        all.extend_from_slice(&out);
        done += n;
    }
    all
}

#[test]
fn room_zero_is_bit_identical() {
    let plain = engine();
    let wet = engine();
    wet.set_reverb(&noise(5000, 9), &noise(5000, 10));
    wet.set_mix(1.0, 0.0);
    assert_eq!(render(&plain, 30000), render(&wet, 30000));
}

#[test]
fn none_is_bit_identical_after_clear() {
    let plain = engine();
    let wet = engine();
    // Quiet, so the limiter (slow release) never engages.
    let quiet = |v: Vec<f32>| v.into_iter().map(|x| x * 0.001).collect::<Vec<_>>();
    wet.set_reverb(&quiet(noise(5000, 9)), &quiet(noise(5000, 10)));
    wet.set_mix(1.0, 0.5);
    render(&wet, 20000);
    wet.clear_reverb();
    render(&wet, 20000); // the tail fades out (50 ms) and the convolver retires
    render(&plain, 40000);
    let (a, b) = (render(&plain, 4096), render(&wet, 4096));
    let first = a.iter().zip(&b).position(|(x, y)| x != y);
    assert_eq!(first, None, "first difference; plain {:?} wet {:?}", first.map(|i| a[i]), first.map(|i| b[i]));
}

#[test]
fn room_adds_the_wet_signal_and_dry_scales_the_direct_one() {
    let e = engine();
    e.set_reverb(&delta(10, 0, 1.0), &delta(10, 0, 1.0));
    e.set_mix(0.0, 1.0);
    let wet_only = render(&e, 30000);
    let plain = render(&engine(), 30000);
    // A delta impulse returns the (steady) input: dry 0 + room 1 == plain.
    for i in 20000..30000 {
        assert!((wet_only[i] - plain[i]).abs() < 1e-4, "at {i}");
    }
    e.set_mix(0.5, 1.0);
    let both = render(&e, 8192);
    let plain2 = render(&engine(), 38192);
    let last = both.len() - 1;
    assert!((both[last] - 1.5 * plain2[38192 * 2 - 1]).abs() < 1e-4);
}

#[test]
fn dry_and_room_zero_is_silence() {
    let e = engine();
    e.set_reverb(&delta(10, 0, 1.0), &delta(10, 0, 1.0));
    e.set_mix(0.0, 0.0);
    let out = render(&e, 20000);
    assert!(out[10000..].iter().all(|&v| v == 0.0));
}

#[test]
fn send_scales_only_the_reverb() {
    let total = |send: Option<f32>, room: f32| {
        let e = engine();
        e.set_reverb(&[0.5], &[0.5]);
        e.set_mix(1.0, room);
        if let Some(send) = send {
            e.set_bus_param(0, BusParam::Send, send);
        }
        render(&e, 9600).split_off(2 * 9000)
    };
    let dry = total(None, 0.0);
    let full = total(None, 1.0);
    let none = total(Some(0.0), 1.0);
    let more = total(Some(1.5), 1.0);
    for i in 0..dry.len() {
        let wet = full[i] - dry[i];
        assert!(wet > 0.01, "the reverb is heard: {wet}");
        assert!((none[i] - dry[i]).abs() < 1e-6);
        assert!((more[i] - dry[i] - 1.5 * wet).abs() < 1e-6);
    }
}

