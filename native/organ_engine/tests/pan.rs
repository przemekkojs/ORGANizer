//! Power-compensated pan and `set_pan` on a sounding handle.

use std::sync::Arc;

use organ_engine::source::{BlockCtx, ReleaseMode, Source, StartParams, VoiceState};
use organ_engine::{Engine, EngineConfig};

const SR: u32 = 48000;
const VALUE: f32 = 0.1;
/// 20 ms at 48 kHz.
const PAN_RAMP: usize = 960;

/// Outputs a constant, so the output is the slot's gains.
struct ConstSource;

impl Source for ConstSource {
    fn start(&self, _v: &mut VoiceState, _p: &StartParams, _random: f64) {}
    fn render(&self, _v: &mut VoiceState, ctx: &BlockCtx, l: &mut [f32], r: &mut [f32]) -> usize {
        l[..ctx.frames].fill(VALUE);
        r[..ctx.frames].fill(VALUE);
        ctx.frames
    }
    fn release_mode(&self) -> ReleaseMode {
        ReleaseMode::Ramp { ms: 60.0 }
    }
    fn attack_ms(&self) -> f32 {
        0.0
    }
    fn bytes(&self) -> usize {
        4
    }
}

fn started(pan: f32) -> Engine {
    let e = Engine::new(EngineConfig {
        sample_rate: SR,
        max_polyphony: 16,
        threads: 1,
        seed: 7,
    });
    let s = e.add_source(Arc::new(ConstSource)).unwrap();
    e.start(1, s, 0, StartParams { rate: 1.0, gain: 1.0, pan, release_limit_ms: 0.0 });
    e
}

fn render(e: &Engine, frames: usize) -> (Vec<f32>, Vec<f32>) {
    let (mut l, mut r) = (Vec::new(), Vec::new());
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

/// The largest sample-to-sample change, starting from `before`.
fn largest_step(before: f32, x: &[f32]) -> f32 {
    x.iter()
        .fold((before, 0.0f32), |(p, m), &v| (v, m.max((v - p).abs())))
        .1
}

#[test]
fn centred_pan_is_unity() {
    let (l, r) = render(&started(0.0), 512);
    assert!((l[511] - VALUE).abs() < 1e-7 && (r[511] - VALUE).abs() < 1e-7);
}

#[test]
fn panned_voice_keeps_power() {
    for pan in [0.3f32, 0.7, 1.0, -0.5] {
        let (l, r) = render(&started(pan), 512);
        let power = l[511] * l[511] + r[511] * r[511];
        assert!((power / (2.0 * VALUE * VALUE) - 1.0).abs() < 1e-3, "pan {pan}: {power}");
    }
    let (l, r) = render(&started(1.0), 512);
    assert_eq!(l[511], 0.0);
    assert!((r[511] - VALUE * std::f32::consts::SQRT_2).abs() < 1e-6);
}

#[test]
fn set_pan_ramps() {
    let e = started(0.0);
    let (l0, r0) = render(&e, 512);
    e.set_pan(1, -1.0);
    let (l, r) = render(&e, 2048);
    let bound = 2.0 * VALUE / PAN_RAMP as f32;
    assert!(largest_step(l0[511], &l) <= bound);
    assert!(largest_step(r0[511], &r) <= bound);
    assert!(r[PAN_RAMP / 2] > 0.3 * VALUE, "still on the way");
    assert!(r[1200..].iter().all(|&x| x == 0.0), "arrived after 25 ms");
    assert!((l[2047] - VALUE * std::f32::consts::SQRT_2).abs() < 1e-6);
}

#[test]
fn set_pan_retargets_mid_ramp() {
    let e = started(0.0);
    let (_, r0) = render(&e, 512);
    e.set_pan(1, -1.0);
    let (_, first) = render(&e, 480);
    e.set_pan(1, 1.0);
    let (l, r) = render(&e, 2048);
    let bound = 3.0 * VALUE / PAN_RAMP as f32;
    assert!(largest_step(r0[511], &first) <= bound);
    assert!(largest_step(first[479], &r) <= bound);
    assert_eq!(l[2047], 0.0);
    assert!((r[2047] - VALUE * std::f32::consts::SQRT_2).abs() < 1e-6);
}

#[test]
fn set_pan_unknown_handle_is_ignored() {
    let e = started(0.3);
    let (before, _) = render(&e, 512);
    let rejected = e.stats().rejected;
    e.set_pan(99, -1.0);
    let (after, _) = render(&e, 512);
    assert_eq!(before[511], after[511]);
    assert_eq!(e.stats().rejected, rejected);
}
