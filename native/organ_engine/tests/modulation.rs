//! Bus swell and tremolo through the public API.

use std::sync::Arc;

use organ_engine::table::TableSource;
use organ_engine::{BusParam, Engine, EngineConfig};

const SR: u32 = 48000;
/// 24 dB down, the closed swell box.
const CLOSED: f32 = 0.063_095_73;

/// An engine with one sine of `hz` held on bus 0.
fn engine(hz: f64, sr: u32) -> Engine {
    let e = Engine::new(EngineConfig {
        sample_rate: sr,
        max_polyphony: 16,
        threads: 1,
        seed: 7,
    });
    let data: Box<[f32]> = (0..2048)
        .map(|i| 0.9 * (std::f64::consts::TAU * i as f64 / 2048.0).sin() as f32)
        .collect();
    let s = e
        .add_source(Arc::new(TableSource::new(data, 8.0, 60.0).unwrap()))
        .unwrap();
    let params = organ_engine::source::StartParams {
        rate: hz / sr as f64,
        gain: 0.05,
        pan: 0.0,
        release_limit_ms: 0.0,
    };
    e.start(1, s, 0, params);
    e
}

/// The left channel of `seconds`, rendered in buffers of 512.
fn render(e: &Engine, sr: u32, seconds: f64) -> Vec<f32> {
    let frames = (seconds * sr as f64).round() as usize;
    let mut left = Vec::with_capacity(frames);
    while left.len() < frames {
        let n = (frames - left.len()).min(512);
        let mut out = vec![0.0f32; n * 2];
        e.render(&mut out, 2);
        left.extend(out.chunks_exact(2).map(|f| f[0]));
    }
    left
}

fn set(e: &Engine, param: BusParam, value: f32) {
    e.set_bus_param(0, param, value);
}

fn close_swell(e: &Engine) {
    set(e, BusParam::SwellGain, CLOSED);
    set(e, BusParam::SwellCutoff, 1500.0);
    set(e, BusParam::SwellWet, 1.0);
}

fn rms(x: &[f32]) -> f64 {
    (x.iter().map(|&v| v as f64 * v as f64).sum::<f64>() / x.len() as f64).sqrt()
}

fn max_step(x: &[f32]) -> f32 {
    x.windows(2).fold(0.0, |m, w| m.max((w[1] - w[0]).abs()))
}

/// Closed-to-open level of a sine of `hz`, in dB.
fn closed_db(hz: f64, sr: u32) -> f64 {
    let level = |closed: bool| {
        let e = engine(hz, sr);
        if closed {
            close_swell(&e);
        }
        render(&e, sr, 0.3);
        rms(&render(&e, sr, 1.0))
    };
    20.0 * (level(true) / level(false)).log10()
}

/// Positions of the upward zero crossings, interpolated, in samples.
fn crossings(x: &[f32]) -> Vec<f64> {
    (1..x.len())
        .filter(|&i| x[i - 1] < 0.0 && x[i] >= 0.0)
        .map(|i| (i - 1) as f64 + (x[i - 1] / (x[i - 1] - x[i])) as f64)
        .collect()
}

/// (time in samples, deviation from 440 Hz in cents) of every period.
fn cents_440(x: &[f32]) -> Vec<(f64, f64)> {
    crossings(x)
        .windows(2)
        .map(|w| {
            let hz = SR as f64 / (w[1] - w[0]);
            ((w[0] + w[1]) / 2.0, 1200.0 * (hz / 440.0).log2())
        })
        .collect()
}

#[test]
fn open_swell_is_a_bit_exact_bypass() {
    let (a, b) = (engine(440.0, SR), engine(440.0, SR));
    set(&b, BusParam::SwellGain, 1.0);
    set(&b, BusParam::SwellWet, 0.0);
    set(&b, BusParam::TremoloOn, 0.0);
    let (x, y) = (render(&a, SR, 1.0), render(&b, SR, 1.0));
    assert!(x.iter().any(|&v| v != 0.0));
    assert!(x.iter().zip(&y).all(|(a, b)| a.to_bits() == b.to_bits()));
}

#[test]
fn reopened_swell_returns_to_a_bit_exact_bypass() {
    let (a, b) = (engine(440.0, SR), engine(440.0, SR));
    close_swell(&b);
    render(&a, SR, 0.5);
    render(&b, SR, 0.5);
    set(&b, BusParam::SwellGain, 1.0);
    set(&b, BusParam::SwellWet, 0.0);
    render(&a, SR, 1.0);
    render(&b, SR, 1.0);
    let (x, y) = (render(&a, SR, 0.1), render(&b, SR, 0.1));
    assert!(x.iter().zip(&y).all(|(a, b)| a.to_bits() == b.to_bits()));
}

#[test]
fn closed_swell_attenuates_low_notes_24_db() {
    let db = closed_db(200.0, SR);
    assert!((db + 24.0).abs() < 0.5, "{db}");
}

#[test]
fn closed_swell_darkens_high_notes() {
    let extra = closed_db(200.0, SR) - closed_db(5000.0, SR);
    assert!(extra > 10.0, "{extra}");
}

#[test]
fn swell_changes_are_smoothed() {
    let (open, e) = (engine(440.0, SR), engine(440.0, SR));
    let (mut x, mut y) = (render(&open, SR, 0.2), render(&e, SR, 0.2));
    let at = y.len();
    set(&e, BusParam::SwellGain, CLOSED);
    x.extend(render(&open, SR, 0.3));
    y.extend(render(&e, SR, 0.3));
    assert!(max_step(&y) <= max_step(&x) + 1e-4);
    // Still loud after 5 ms ...
    assert!(rms(&y[at..at + 240]) > 0.5 * rms(&x[at..at + 240]));
    // ... and after 150 ms within 1 % of the open level from the target.
    let peak = x.iter().fold(0.0f32, |m, &v| m.max(v.abs()));
    let settled = at + 7200;
    assert!((settled..y.len()).all(|i| (y[i] - CLOSED * x[i]).abs() <= 0.01 * peak));
}

#[test]
fn tremolo_modulates_pitch_at_its_rate() {
    let e = engine(440.0, SR);
    set(&e, BusParam::TremoloOn, 1.0);
    render(&e, SR, 0.5);
    let c = cents_440(&render(&e, SR, 2.0));
    let max = c.iter().fold(f64::MIN, |m, p| m.max(p.1));
    let min = c.iter().fold(f64::MAX, |m, p| m.min(p.1));
    let peak = (max - min) / 2.0;
    assert!((peak - 10.0).abs() < 1.5, "{peak}");
    let mid = (max + min) / 2.0;
    let ups: Vec<f64> = c
        .windows(2)
        .filter(|w| w[0].1 < mid && w[1].1 >= mid)
        .map(|w| w[1].0)
        .collect();
    let rate = (ups.len() - 1) as f64 * SR as f64 / (ups[ups.len() - 1] - ups[0]);
    assert!((rate - 5.6).abs() < 0.2, "{rate}");
}

#[test]
fn tremolo_modulates_amplitude() {
    let e = engine(440.0, SR);
    set(&e, BusParam::TremoloOn, 1.0);
    render(&e, SR, 0.5);
    let x = render(&e, SR, 2.0);
    let peaks: Vec<f32> = crossings(&x)
        .windows(2)
        .map(|w| {
            let period = &x[w[0] as usize..w[1] as usize];
            period.iter().fold(0.0f32, |m, &v| m.max(v.abs()))
        })
        .collect();
    let max = peaks.iter().fold(0.0f32, |m, &v| m.max(v));
    let min = peaks.iter().fold(f32::MAX, |m, &v| m.min(v));
    let expected = 1.18 / 0.82;
    assert!((max / min / expected - 1.0).abs() < 0.05, "{}", max / min);
}

#[test]
fn tremolo_ramps_in_and_out_without_clicks() {
    let plain = max_step(&render(&engine(440.0, SR), SR, 0.5));
    let e = engine(440.0, SR);
    render(&e, SR, 0.1);
    assert!(!e.debug_bus_pitch_active(0));
    set(&e, BusParam::TremoloOn, 1.0);
    let mut x = render(&e, SR, 0.05);
    assert!(e.debug_bus_pitch_active(0));
    // Depth is below 0.3 of full (10 cents) during the first 50 ms.
    assert!(cents_440(&x).iter().all(|p| p.1.abs() < 3.0));
    x.extend(render(&e, SR, 0.6));
    set(&e, BusParam::TremoloOn, 0.0);
    x.extend(render(&e, SR, 0.15));
    x.extend(render(&e, SR, 512.0 / SR as f64));
    assert!(!e.debug_bus_pitch_active(0));
    x.extend(render(&e, SR, 0.2));
    // The tremolo itself raises the peak (and so the step) by its amplitude depth.
    assert!(max_step(&x) <= plain * 1.18 + 1e-4, "{}", max_step(&x));
}

#[test]
fn sample_rate_change_keeps_the_cutoff_in_hz() {
    let low = closed_db(5000.0, SR);
    let high = closed_db(5000.0, 96000);
    assert!((low - high).abs() < 0.5, "{low} {high}");

    // The same through `set_sample_rate` on a running engine.
    let level = |closed: bool| {
        let e = engine(5000.0, SR);
        if closed {
            close_swell(&e);
        }
        render(&e, SR, 0.3);
        e.set_sample_rate(96000); // the held note now sounds at 10 kHz
        render(&e, 96000, 0.3);
        rms(&render(&e, 96000, 0.5))
    };
    let switched = 20.0 * (level(true) / level(false)).log10();
    let fresh = closed_db(10000.0, 96000);
    assert!((switched - fresh).abs() < 0.5, "{switched} {fresh}");
}

#[test]
fn non_finite_and_unknown_params_are_ignored() {
    let (a, b) = (engine(440.0, SR), engine(440.0, SR));
    set(&b, BusParam::SwellGain, f32::NAN);
    set(&b, BusParam::SwellWet, f32::INFINITY);
    set(&b, BusParam::TremoloOn, f32::NAN);
    assert_eq!(render(&a, SR, 0.2), render(&b, SR, 0.2));
    assert_eq!(BusParam::from_index(13), None);
    assert_eq!(BusParam::from_index(12), Some(BusParam::Send));
}

#[test]
fn a_voice_without_the_lfo_ignores_the_tremolo_but_not_the_swell() {
    let dry_engine = |tremolo: bool, closed: bool| {
        let e = engine(440.0, SR);
        e.release_all();
        render(&e, SR, 0.2);
        if tremolo {
            set(&e, BusParam::TremoloPitch, 30.0);
            set(&e, BusParam::TremoloAmp, 0.5);
            set(&e, BusParam::TremoloTone, 0.5);
            set(&e, BusParam::TremoloOn, 1.0);
        }
        if closed {
            close_swell(&e);
        }
        let data: Box<[f32]> = (0..2048)
            .map(|i| 0.9 * (std::f64::consts::TAU * i as f64 / 2048.0).sin() as f32)
            .collect();
        let s = e
            .add_source(Arc::new(TableSource::new(data, 8.0, 60.0).unwrap()))
            .unwrap();
        let params = organ_engine::source::StartParams {
            rate: 440.0 / SR as f64,
            gain: 0.05,
            pan: 0.0,
            release_limit_ms: 0.0,
        };
        e.start_without_lfo(2, s, 0, params);
        render(&e, SR, 0.5);
        render(&e, SR, 1.0)
    };
    let steady = dry_engine(false, false);
    let shaken = dry_engine(true, false);
    for (a, b) in steady.iter().zip(&shaken) {
        assert!((a - b).abs() < 1e-3 * 0.05, "{a} vs {b}");
    }
    let level = 20.0 * (rms(&dry_engine(true, true)) / rms(&steady)).log10();
    assert!(level < -12.0, "the swell still closes it: {level} dB");
}

#[test]
fn voices_with_and_without_the_lfo_share_a_bus() {
    let e = engine(440.0, SR);
    set(&e, BusParam::TremoloAmp, 0.5);
    set(&e, BusParam::TremoloOn, 1.0);
    render(&e, SR, 0.6);
    let alone = rms(&render(&e, SR, 1.0));
    let data: Box<[f32]> = vec![0.9f32; 2048].into_boxed_slice();
    let s = e
        .add_source(Arc::new(TableSource::new(data, 8.0, 60.0).unwrap()))
        .unwrap();
    let params = organ_engine::source::StartParams {
        rate: 440.0 / SR as f64,
        gain: 0.05,
        pan: 0.0,
        release_limit_ms: 0.0,
    };
    e.start_without_lfo(2, s, 0, params);
    render(&e, SR, 0.2);
    let both = render(&e, SR, 1.0);
    let mean = both.iter().map(|&x| x as f64).sum::<f64>() / both.len() as f64;
    assert!(mean > 0.03, "the steady voice is there: {mean}");
    let rest: Vec<f32> = both.iter().map(|&x| x - mean as f32).collect();
    assert!((rms(&rest) / alone - 1.0).abs() < 0.05);
}
