//! `SynthSource` driven directly, block by block, with a real `ParamTable`.
#![cfg(feature = "synth")]

use std::sync::Arc;
use std::time::Instant;

use organ_engine::params::{ParamTable, PARAM_BLOCK_LEN};
use organ_engine::source::{BlockCtx, Source, StartParams, VoiceState};
use organ_engine::synth::*;
use organ_engine::{Engine, EngineConfig};

const SR: f32 = 48000.0;
const F0: f64 = 220.0;
const BLOCK_ID: u16 = 3;

/// Single sines at harmonics 1, 3, 7, 15 (amplitude 0.5 each).
fn sine_tables() -> Box<[f32]> {
    let mut t = vec![0.0f32; SYNTH_BANDS * SYNTH_TABLE_LEN];
    for (b, h) in [1usize, 3, 7, 15].into_iter().enumerate() {
        for i in 0..SYNTH_TABLE_LEN {
            t[b * SYNTH_TABLE_LEN + i] =
                0.5 * (std::f64::consts::TAU * (h * i) as f64 / SYNTH_TABLE_LEN as f64).sin() as f32;
        }
    }
    t.into_boxed_slice()
}

fn zero_tables() -> Box<[f32]> {
    vec![0.0f32; SYNTH_BANDS * SYNTH_TABLE_LEN].into_boxed_slice()
}

/// Quiet statics: fast attack, no chiff, noise, overshoot, drift, detune, pan.
fn base_statics() -> [f32; STATIC_LEN] {
    let mut s = [0.0f32; STATIC_LEN];
    for b in 0..4 {
        s[S_TAU0 + b] = 0.005;
    }
    s[S_OVER_TAU] = 0.02;
    s[S_REL_TAU] = 0.05;
    s[S_CHIFF_FREQ] = 660.0;
    s[S_CHIFF_Q] = 6.0;
    s[S_CHIFF_TAU] = 0.02;
    s[S_NOISE_FREQ] = 880.0;
    s[S_NOISE_Q] = 1.5;
    s[S_DRIFT_RATE] = 0.5;
    s
}

fn neutral_live() -> [f32; PARAM_BLOCK_LEN] {
    let mut b = [0.0f32; PARAM_BLOCK_LEN];
    for (i, v) in [1.0, 1.0, 1.0, 1.0, 1.0, 0.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0]
        .into_iter()
        .enumerate()
    {
        b[i] = v;
    }
    b
}

struct Rig {
    src: SynthSource,
    v: VoiceState,
    params: ParamTable,
    pitch: Option<f32>,
}

impl Rig {
    fn with(tables: Box<[f32]>, statics: [f32; STATIC_LEN], live: [f32; PARAM_BLOCK_LEN]) -> Rig {
        let src = SynthSource::new(tables, statics, BLOCK_ID, SR).unwrap();
        let mut params = ParamTable::new();
        params.set(BLOCK_ID, &live, false);
        let mut v = VoiceState::default();
        src.start(
            &mut v,
            &StartParams {
                rate: F0 / SR as f64,
                gain: 1.0,
                pan: 0.0,
                release_limit_ms: 0.0,
            },
            0.0,
        );
        Rig { src, v, params, pitch: None }
    }

    fn new(statics: [f32; STATIC_LEN]) -> Rig {
        Rig::with(sine_tables(), statics, neutral_live())
    }

    fn set_live(&mut self, f: impl FnOnce(&mut [f32; PARAM_BLOCK_LEN]), glide: bool) {
        let mut b = neutral_live();
        // Read the current target back is not exposed: callers pass full values.
        f(&mut b);
        self.params.set(BLOCK_ID, &b, glide);
    }

    /// Render `frames` in blocks of `block`; returns (L, R, frames actually produced).
    fn render_blocks(&mut self, frames: usize, block: usize) -> (Vec<f32>, Vec<f32>) {
        let (mut ol, mut or) = (Vec::new(), Vec::new());
        let mut done = 0;
        let pitch_buf = vec![self.pitch.unwrap_or(1.0); block];
        while done < frames {
            let n = (frames - done).min(block);
            self.params.advance(n, SR);
            let ctx = BlockCtx {
                sample_rate: SR,
                frames: n,
                pitch: self.pitch.map(|_| &pitch_buf[..n]),
                params: &self.params,
            };
            let mut l = vec![0.0f32; n];
            let mut r = vec![0.0f32; n];
            let got = self.src.render(&mut self.v, &ctx, &mut l, &mut r);
            ol.extend_from_slice(&l[..got]);
            or.extend_from_slice(&r[..got]);
            done += n;
            if got < n {
                break;
            }
        }
        (ol, or)
    }

    fn render(&mut self, frames: usize) -> (Vec<f32>, Vec<f32>) {
        self.render_blocks(frames, 512)
    }
}

fn rms(x: &[f32]) -> f64 {
    (x.iter().map(|&v| (v as f64) * (v as f64)).sum::<f64>() / x.len().max(1) as f64).sqrt()
}

/// Magnitude of the DFT at `hz` (amplitude of a sine at that frequency).
fn dft(x: &[f32], hz: f64) -> f64 {
    let (mut re, mut im) = (0.0f64, 0.0f64);
    for (i, &v) in x.iter().enumerate() {
        let a = std::f64::consts::TAU * hz * i as f64 / SR as f64;
        re += v as f64 * a.cos();
        im += v as f64 * a.sin();
    }
    2.0 * (re * re + im * im).sqrt() / x.len() as f64
}

/// Frequency from interpolated upward zero crossings.
fn zero_cross_hz(x: &[f32]) -> f64 {
    let mut times = Vec::new();
    for i in 1..x.len() {
        if x[i - 1] < 0.0 && x[i] >= 0.0 {
            let f = x[i - 1] as f64 / (x[i - 1] as f64 - x[i] as f64);
            times.push(i as f64 - 1.0 + f);
        }
    }
    (times.len() - 1) as f64 * SR as f64 / (times[times.len() - 1] - times[0])
}

fn only_band0() -> impl FnOnce(&mut [f32; PARAM_BLOCK_LEN]) {
    |b| {
        b[L_BAND0 + 1] = 0.0;
        b[L_BAND0 + 2] = 0.0;
        b[L_BAND0 + 3] = 0.0;
    }
}

#[test]
fn steady_state_is_the_sum_of_the_band_tables() {
    let mut rig = Rig::new(base_statics());
    rig.render(48000);
    let pos0 = rig.v.pos;
    let (l, r) = rig.render(512);
    assert_eq!(l, r);
    for (i, &x) in l.iter().enumerate() {
        let phi = pos0 + i as f64 * F0 / SR as f64;
        let want: f64 = [1.0, 3.0, 7.0, 15.0]
            .iter()
            .map(|h| 0.5 * (std::f64::consts::TAU * h * phi).sin())
            .sum();
        // Linear interpolation of the 15th harmonic alone costs up to ~1.3e-4.
        assert!((x as f64 - want).abs() < 3e-4, "sample {i}: {x} vs {want}");
    }
}

#[test]
fn band_gains_scale_their_bands_only() {
    let mut full = Rig::new(base_statics());
    let mut cut = Rig::with(sine_tables(), base_statics(), {
        let mut b = neutral_live();
        b[L_BAND0 + 3] = 0.0;
        b
    });
    full.render(24000);
    cut.render(24000);
    let (a, _) = full.render(4800);
    let (b, _) = cut.render(4800);
    for h in [1.0, 3.0, 7.0] {
        let ra = dft(&a, F0 * h);
        let rb = dft(&b, F0 * h);
        let db = 20.0 * (rb / ra).log10();
        assert!(db.abs() < 0.1, "harmonic {h}: {db} dB");
    }
    let leak = 20.0 * (dft(&b, F0 * 15.0) / 0.5).log10();
    assert!(leak < -90.0, "band 3 leak {leak} dB");
}

fn crossing_time(rig: &mut Rig, level: f32, max_s: f32) -> f64 {
    let mut t = 0.0;
    while t < max_s as f64 {
        rig.render_blocks(8, 8);
        t += 8.0 / SR as f64;
        if SynthSource::envelope(&rig.v, 0) >= level {
            return t;
        }
    }
    f64::NAN
}

#[test]
fn attack_time_follows_tau_and_attack_multiplier() {
    let mut s = base_statics();
    s[S_TAU0] = 0.02;
    let mut a = Rig::new(s);
    let t = crossing_time(&mut a, 0.632, 1.0);
    assert!((t - 0.02).abs() < 0.001, "t = {t}");
    let mut b = Rig::with(sine_tables(), s, {
        let mut l = neutral_live();
        l[L_ATTACK] = 2.0;
        l
    });
    let t2 = crossing_time(&mut b, 0.632, 1.0);
    assert!((t2 - 0.04).abs() < 0.002, "t2 = {t2}");
}

#[test]
fn overshoot_peaks_above_steady_and_settles() {
    let mut s = base_statics();
    s[S_OVER0 + 3] = 1.0;
    s[S_OVER_TAU] = 0.02;
    s[S_TAU0 + 3] = 0.002;
    let mut rig = Rig::new(s);
    let mut peak = 0.0f32;
    for _ in 0..(0.2 * SR as f64 / 8.0) as usize {
        rig.render_blocks(8, 8);
        peak = peak.max(SynthSource::envelope(&rig.v, 3));
    }
    assert!(peak > 1.3, "peak {peak}");
    let settled = SynthSource::envelope(&rig.v, 3);
    assert!((settled - 1.0).abs() < 0.02, "settled {settled}");
}

#[test]
fn chiff_is_a_decaying_band_limited_burst() {
    let mut s = base_statics();
    s[S_CHIFF_GAIN] = 0.3;
    let mut rig = Rig::with(zero_tables(), s, neutral_live());
    let (l, _) = rig.render(48000 / 4);
    let early = rms(&l[..960]);
    let late = rms(&l[7200..9600]);
    assert!(early > 10.0 * late, "early {early} late {late}");
    // Power centroid of the burst.
    let burst = &l[..2400];
    let (mut num, mut den) = (0.0, 0.0);
    let mut hz = 200.0;
    while hz <= 2000.0 {
        let p = dft(burst, hz).powi(2);
        num += hz * p;
        den += p;
        hz += 20.0;
    }
    let centroid = num / den;
    assert!((centroid - 660.0).abs() < 66.0, "centroid {centroid}");
}

#[test]
fn chiff_goes_inactive_and_costs_nothing() {
    let mut s = base_statics();
    s[S_CHIFF_GAIN] = 0.3;
    let mut rig = Rig::new(s);
    rig.render(480);
    assert!(SynthSource::chiff_active(&rig.v));
    rig.render(48000 / 2);
    assert!(!SynthSource::chiff_active(&rig.v));
}

#[test]
fn noise_follows_its_multiplier() {
    let mut s = base_statics();
    s[S_NOISE_GAIN] = 0.01;
    let run = |m: f32| {
        let mut rig = Rig::with(zero_tables(), s, {
            let mut l = neutral_live();
            l[L_NOISE] = m;
            l
        });
        rig.render(24000).0
    };
    let (n1, n4, n0) = (rms(&run(1.0)), rms(&run(4.0)), rms(&run(0.0)));
    assert!((n4 / n1 - 4.0).abs() < 0.4, "ratio {}", n4 / n1);
    assert_eq!(n0, 0.0);
    // With a tonal part: multiplier 0 gives exactly the tonal output.
    let mut quiet = base_statics();
    quiet[S_NOISE_GAIN] = 0.0;
    let tonal = Rig::new(quiet).render(4800).0;
    let mut with = Rig::with(sine_tables(), s, {
        let mut l = neutral_live();
        l[L_NOISE] = 0.0;
        l
    });
    let got = with.render(4800).0;
    let max = tonal.iter().zip(&got).map(|(a, b)| (a - b).abs()).fold(0.0f32, f32::max);
    assert!(max < 1e-6, "max {max}");
}

fn release_frames(live_release: f32) -> usize {
    let mut rig = Rig::with(sine_tables(), base_statics(), {
        let mut l = neutral_live();
        l[L_RELEASE] = live_release;
        l
    });
    rig.render(48000);
    rig.src.release(&mut rig.v);
    let mut total = 0;
    loop {
        let n = 64;
        rig.params.advance(n, SR);
        let ctx = BlockCtx {
            sample_rate: SR,
            frames: n,
            pitch: None,
            params: &rig.params,
        };
        let (mut l, mut r) = (vec![0.0f32; n], vec![0.0f32; n]);
        let got = rig.src.render(&mut rig.v, &ctx, &mut l, &mut r);
        total += got;
        if got < n {
            return total;
        }
        assert!(total < 10 * 48000, "never ended");
    }
}

#[test]
fn release_ends_the_instance() {
    let t1 = release_frames(1.0) as f64 / SR as f64;
    assert!(t1 < 0.05 * (1e4f64).ln() * 1.2, "t1 = {t1}");
    assert!(t1 > 0.2);
    let t2 = release_frames(2.0) as f64 / SR as f64;
    assert!((t2 / t1 - 2.0).abs() < 0.2, "ratio {}", t2 / t1);
}

#[test]
fn detune_and_width_shift_the_pitch() {
    let mut s = base_statics();
    s[S_DETUNE] = 5.0;
    let mut live = neutral_live();
    only_band0()(&mut live);
    let mut rig = Rig::with(sine_tables(), s, live);
    rig.render(4800);
    let (x, _) = rig.render(96000);
    let want = 220.0 * (5.0f64 / 1200.0).exp2();
    let got = zero_cross_hz(&x);
    let cents = 1200.0 * (got / want).log2();
    assert!(cents.abs() < 0.05, "off by {cents} cents ({got} Hz)");
    live[L_WIDTH] = 0.0;
    let mut flat = Rig::with(sine_tables(), s, live);
    flat.render(4800);
    let (y, _) = flat.render(96000);
    let cents0 = 1200.0 * (zero_cross_hz(&y) / 220.0).log2();
    assert!(cents0.abs() < 0.01, "width 0: {cents0} cents");
}

#[test]
fn pan_follows_width_live() {
    let mut s = base_statics();
    s[S_PAN] = 0.5;
    let mut rig = Rig::new(s);
    rig.render(4800);
    let (l, r) = rig.render(9600);
    let ratio = rms(&r) / rms(&l);
    assert!((ratio - 2.0).abs() < 0.02, "ratio {ratio}");
    rig.set_live(|b| b[L_WIDTH] = 0.0, true);
    let (l, r) = rig.render(48000 / 5);
    let n = l.len();
    let tail: f64 = l[n - 512..].iter().zip(&r[n - 512..]).map(|(a, b)| (a - b).abs() as f64).fold(0.0, f64::max);
    assert!(tail < 1e-3, "L-R after glide {tail}");
    // The L-R difference dies away smoothly: window peaks never drop by more than 3x.
    let diff: Vec<f32> = l.iter().zip(&r).map(|(a, b)| (a - b).abs()).collect();
    let peaks: Vec<f32> = diff.chunks(256).map(|c| c.iter().cloned().fold(0.0, f32::max)).collect();
    for w in peaks.windows(2) {
        assert!(w[1] <= w[0] * 1.05 + 1e-4 && w[1] >= w[0] * 0.3 - 1e-3, "window peaks {w:?}");
    }
}

#[test]
fn pitch_buffer_modulates_the_step() {
    let mut live = neutral_live();
    only_band0()(&mut live);
    let mut rig = Rig::with(sine_tables(), base_statics(), live);
    rig.pitch = Some(2.0);
    rig.render(4800);
    let (x, _) = rig.render(48000);
    let got = zero_cross_hz(&x);
    assert!((got / 440.0 - 1.0).abs() < 1e-3, "{got}");
}

#[test]
fn drift_stays_within_its_depth() {
    let mut s = base_statics();
    s[S_DRIFT_PITCH] = 0.4;
    s[S_DRIFT_AMP] = 0.02;
    s[S_DRIFT_RATE] = 0.5;
    let mut live = neutral_live();
    only_band0()(&mut live);
    let mut rig = Rig::with(sine_tables(), s, live);
    rig.render(14400);
    let mut max_cents = 0.0f64;
    let mut max_dev = 0.0f64;
    let mut min_dev = 0.0f64;
    for _ in 0..(4 * 48000 / 2400) {
        let mut peak = 0.0f32;
        // 2400 frames in blocks of 64 for the pitch, one window for the peak.
        let mut sum_adv = 0.0;
        for _ in 0..(2400 / 64) {
            let before = rig.v.pos;
            let (l, _) = rig.render_blocks(64, 64);
            peak = l.iter().fold(peak, |m, &v| m.max(v.abs()));
            sum_adv += (rig.v.pos - before).rem_euclid(1.0);
        }
        let f = sum_adv / (37.0 * 64.0) * SR as f64;
        max_cents = max_cents.max((1200.0 * (f / F0).log2()).abs());
        let dev = peak as f64 / 0.5 - 1.0;
        max_dev = max_dev.max(dev);
        min_dev = min_dev.min(dev);
    }
    assert!(max_cents < 0.45, "pitch {max_cents} cents");
    assert!(max_dev < 0.025 && min_dev > -0.025, "amp {min_dev}..{max_dev}");
}

#[test]
fn same_seed_same_output_and_random_changes_phase_only() {
    let mut s = base_statics();
    s[S_NOISE_GAIN] = 0.01;
    s[S_CHIFF_GAIN] = 0.1;
    let make = |random: f64| {
        let src = SynthSource::new(sine_tables(), s, BLOCK_ID, SR).unwrap();
        let mut v = VoiceState::default();
        src.start(&mut v, &StartParams { rate: F0 / SR as f64, gain: 1.0, pan: 0.0, release_limit_ms: 0.0 }, random);
        Rig {
            src,
            v,
            params: {
                let mut p = ParamTable::new();
                p.set(BLOCK_ID, &neutral_live(), false);
                p
            },
            pitch: None,
        }
    };
    let a = make(0.25).render(4800).0;
    let b = make(0.25).render(4800).0;
    assert_eq!(a, b);
    let c = make(0.6).render(4800).0;
    assert_ne!(a, c);
    let (ra, rc) = (rms(&a[2400..]), rms(&c[2400..]));
    assert!((ra / rc - 1.0).abs() < 0.02, "{ra} vs {rc}");
}

#[test]
fn rejects_bad_construction() {
    let ok = || SynthSource::new(sine_tables(), base_statics(), 0, SR);
    assert!(ok().is_ok());
    let short = vec![0.0f32; SYNTH_BANDS * 2047].into_boxed_slice();
    assert!(SynthSource::new(short, base_statics(), 0, SR).is_err());
    let mut s = base_statics();
    s[S_PAN] = f32::NAN;
    assert!(SynthSource::new(sine_tables(), s, 0, SR).is_err());
    assert!(SynthSource::new(sine_tables(), base_statics(), 256, SR).is_err());
}

#[test]
#[ignore]
fn perf_1000_synth_instances_512_frames() {
    let engine = Engine::new(EngineConfig {
        sample_rate: 48000,
        max_polyphony: 2048,
        threads: 0,
        seed: 1,
    });
    let mut s = base_statics();
    s[S_NOISE_GAIN] = 0.01;
    s[S_CHIFF_GAIN] = 0.1;
    s[S_PAN] = 0.3;
    let ids: Vec<_> = (0..8)
        .map(|k| {
            let mut st = s;
            st[S_OCTAVE_POS] = k as f32 - 4.0;
            engine
                .add_source(Arc::new(SynthSource::new(sine_tables(), st, k as u16, SR).unwrap()))
                .unwrap()
        })
        .collect();
    for k in 0..8u16 {
        engine.set_param_block(k, &neutral_live(), false);
    }
    for h in 1..=1000u64 {
        engine.start(
            h,
            ids[h as usize % 8],
            (h % 4) as u8,
            StartParams { rate: (55.0 + (h % 90) as f64 * 9.0) / 48000.0, gain: 0.001, pan: 0.0, release_limit_ms: 0.0 },
        );
    }
    let mut out = vec![0.0f32; 512 * 2];
    let mut times = Vec::new();
    for block in 0..2020 {
        let t = Instant::now();
        engine.render(&mut out, 2);
        if block >= 20 {
            times.push(t.elapsed().as_nanos() as u64);
        }
    }
    times.sort_unstable();
    let period = 512.0 / 48000.0 * 1e9;
    let (p50, p99, max) = (times[times.len() / 2], times[times.len() * 99 / 100], *times.last().unwrap());
    println!(
        "perf synth 1000 instances: p50 {:.0} us, p99 {:.0} us ({:.1} % of period), max {:.0} us",
        p50 as f64 / 1e3,
        p99 as f64 / 1e3,
        p99 as f64 / period * 100.0,
        max as f64 / 1e3
    );
    assert!((p99 as f64) < 0.5 * period, "p99 above half a period");
}
