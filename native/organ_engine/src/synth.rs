//! Multi-band synthesizer pipe: four band tables on one shared phase, each
//! with its own envelope (attack, overshoot, release), plus band-passed wind
//! noise and chiff, slow drift and stereo placement. Everything the user can
//! change comes from the voice's live parameter block (`ctx.params`), read
//! once per block; per-sample work has no `exp`/`pow`/`sin`.
//!
//! The index layout mirrors `sound/synth/layout.py`.

use crate::params::MAX_PARAM_BLOCKS;
use crate::source::{BlockCtx, ReleaseMode, Source, StartParams, VoiceState};
use crate::svf::{Svf, SvfCoefs};

pub const SYNTH_BANDS: usize = 4;
pub const SYNTH_TABLE_LEN: usize = 2048;
pub const STATIC_LEN: usize = 23;
pub const LIVE_LEN: usize = 12;
/// Frames between drift, width and pan updates.
pub const CHUNK: usize = 16;

// Static vector.
pub const S_TAU0: usize = 0;
pub const S_OVER0: usize = 4;
pub const S_OVER_TAU: usize = 8;
pub const S_REL_TAU: usize = 9;
pub const S_CHIFF_GAIN: usize = 10;
pub const S_CHIFF_FREQ: usize = 11;
pub const S_CHIFF_Q: usize = 12;
pub const S_CHIFF_TAU: usize = 13;
pub const S_NOISE_GAIN: usize = 14;
pub const S_NOISE_FREQ: usize = 15;
pub const S_NOISE_Q: usize = 16;
pub const S_PAN: usize = 17;
pub const S_DETUNE: usize = 18;
pub const S_DRIFT_RATE: usize = 19;
pub const S_DRIFT_PITCH: usize = 20;
pub const S_DRIFT_AMP: usize = 21;
pub const S_OCTAVE_POS: usize = 22;

// Live block.
pub const L_VOLUME: usize = 0;
pub const L_BAND0: usize = 1;
pub const L_TREBLE_DB: usize = 5;
pub const L_ATTACK: usize = 6;
pub const L_OVERSHOOT: usize = 7;
pub const L_CHIFF: usize = 8;
pub const L_NOISE: usize = 9;
pub const L_RELEASE: usize = 10;
pub const L_WIDTH: usize = 11;

// VoiceState layout.
const A_E: usize = 0; // 0..4 band envelopes
const A_D: usize = 4;
const A_C: usize = 5;
const A_CHIFF_SVF: usize = 6; // 6..8
const A_NOISE_SVF: usize = 8; // 8..10
const A_DRIFT: usize = 10;
const I_RNG: usize = 0;
const I_CHIFF_ACTIVE: usize = 1;

const MASK: usize = SYNTH_TABLE_LEN - 1;
const TAU: f32 = std::f32::consts::TAU;

pub struct SynthSource {
    tables: Box<[f32]>,
    statics: [f32; STATIC_LEN],
    block: u16,
    chiff_svf: SvfCoefs,
    noise_svf: SvfCoefs,
    seed: u32,
}

impl SynthSource {
    pub fn new(
        tables: Box<[f32]>,
        statics: [f32; STATIC_LEN],
        block: u16,
        sample_rate: f32,
    ) -> Result<SynthSource, &'static str> {
        if tables.len() != SYNTH_BANDS * SYNTH_TABLE_LEN {
            return Err("tables must hold 4 bands of 2048 samples");
        }
        if tables.iter().any(|v| !v.is_finite()) || statics.iter().any(|v| !v.is_finite()) {
            return Err("tables and statics must be finite");
        }
        if block as usize >= MAX_PARAM_BLOCKS {
            return Err("parameter block out of range");
        }
        if !(sample_rate.is_finite() && sample_rate > 0.0) {
            return Err("bad sample rate");
        }
        let mut seed = 0x9E37_79B9u32;
        for v in statics.iter() {
            seed = (seed ^ v.to_bits()).wrapping_mul(0x0100_0193).rotate_left(5);
        }
        Ok(SynthSource {
            chiff_svf: SvfCoefs::new(
                statics[S_CHIFF_FREQ],
                statics[S_CHIFF_Q].max(0.1),
                sample_rate,
            ),
            noise_svf: SvfCoefs::new(
                statics[S_NOISE_FREQ],
                statics[S_NOISE_Q].max(0.1),
                sample_rate,
            ),
            tables,
            statics,
            block,
            seed,
        })
    }

    /// Test accessor: is the chiff of this instance still sounding?
    pub fn chiff_active(v: &VoiceState) -> bool {
        v.aux_i[I_CHIFF_ACTIVE] != 0
    }

    /// Test accessor: band envelope `b` of this instance.
    pub fn envelope(v: &VoiceState, b: usize) -> f32 {
        v.aux[A_E + b]
    }
}

#[inline]
fn white(state: &mut u32) -> f32 {
    let mut x = *state;
    x ^= x << 13;
    x ^= x >> 17;
    x ^= x << 5;
    *state = x;
    (x as i32) as f32 * (1.0 / 2_147_483_648.0)
}

/// Seconds -> per-sample one-pole coefficient; 0 or less is instant.
#[inline]
fn pole(seconds: f32, sr: f32) -> f32 {
    let t = seconds * sr;
    if t <= 1e-6 {
        1.0
    } else {
        1.0 - (-1.0 / t).exp()
    }
}

impl Source for SynthSource {
    fn start(&self, v: &mut VoiceState, p: &StartParams, random: f64) {
        v.pos = random;
        v.rate = p.rate;
        v.released = false;
        v.aux = [0.0; 16];
        v.aux[A_D] = 1.0;
        v.aux[A_C] = 1.0;
        v.aux[A_DRIFT] = ((random * 13.7).fract()) as f32;
        let r = (random * 4_294_967_296.0) as u32;
        v.aux_i[I_RNG] = (self.seed ^ r.wrapping_mul(0x85EB_CA6B)) | 1;
        v.aux_i[I_CHIFF_ACTIVE] = 1;
    }

    fn render(&self, v: &mut VoiceState, ctx: &BlockCtx, l: &mut [f32], r: &mut [f32]) -> usize {
        let n = ctx.frames;
        let sr = ctx.sample_rate;
        let s = &self.statics;
        let pr = |i: usize| ctx.params.get(self.block, i);

        // Live values, once per block.
        let (vol0, vol1) = pr(L_VOLUME);
        let treble = pr(L_TREBLE_DB).1;
        let attack = pr(L_ATTACK).1.max(0.01);
        let overshoot = pr(L_OVERSHOOT).1;
        let chiff_mul = pr(L_CHIFF).1;
        let noise_mul = pr(L_NOISE).1;
        let release = pr(L_RELEASE).1.max(0.01);
        let (w0, w1) = pr(L_WIDTH);
        let mut g = [0.0f32; SYNTH_BANDS];
        let mut dg = [0.0f32; SYNTH_BANDS];
        let mut att = [0.0f32; SYNTH_BANDS];
        let mut rel = [0.0f32; SYNTH_BANDS];
        let mut over = [0.0f32; SYNTH_BANDS];
        for b in 0..SYNTH_BANDS {
            let (b0, b1) = pr(L_BAND0 + b);
            let tilt = 10f32.powf(b as f32 * treble * s[S_OCTAVE_POS] / 20.0);
            g[b] = b0 * vol0 * tilt;
            dg[b] = (b1 * vol1 * tilt - g[b]) / n as f32;
            att[b] = pole(s[S_TAU0 + b] * attack, sr);
            rel[b] = pole(s[S_REL_TAU] * release * (1.0 - 0.15 * b as f32), sr);
            over[b] = s[S_OVER0 + b] * overshoot;
        }
        let od = (-1.0 / (s[S_OVER_TAU] * attack * sr).max(1e-6)).exp();
        let cd = (-1.0 / (s[S_CHIFF_TAU] * sr).max(1e-6)).exp();
        let noise_g = s[S_NOISE_GAIN] * noise_mul;
        let chiff_g = s[S_CHIFF_GAIN] * chiff_mul;

        // Instance state.
        let mut e = [v.aux[A_E], v.aux[A_E + 1], v.aux[A_E + 2], v.aux[A_E + 3]];
        let mut d = v.aux[A_D];
        let mut c = v.aux[A_C];
        let mut chiff_svf = Svf {
            ic1: v.aux[A_CHIFF_SVF],
            ic2: v.aux[A_CHIFF_SVF + 1],
        };
        let mut noise_svf = Svf {
            ic1: v.aux[A_NOISE_SVF],
            ic2: v.aux[A_NOISE_SVF + 1],
        };
        let mut dphi = v.aux[A_DRIFT];
        let mut rng = v.aux_i[I_RNG];
        let mut chiff_on = v.aux_i[I_CHIFF_ACTIVE] != 0;
        let released = v.released;
        let mut pos = v.pos;
        let rate = v.rate;
        let tables = &*self.tables;
        let t0 = &tables[..SYNTH_TABLE_LEN];
        let t1 = &tables[SYNTH_TABLE_LEN..2 * SYNTH_TABLE_LEN];
        let t2 = &tables[2 * SYNTH_TABLE_LEN..3 * SYNTH_TABLE_LEN];
        let t3 = &tables[3 * SYNTH_TABLE_LEN..];

        let mut done = n;
        let mut i = 0;
        'outer: while i < n {
            let len = (n - i).min(CHUNK);
            let tmid = (i as f32 + 0.5 * len as f32) / n as f32;
            let w = w0 + (w1 - w0) * tmid;
            dphi += s[S_DRIFT_RATE] * len as f32 / sr;
            dphi -= dphi.floor();
            let ds = (TAU * dphi).sin();
            let step_factor =
                ((s[S_DETUNE] * w + s[S_DRIFT_PITCH] * w * ds) / 1200.0).exp2() as f64;
            let amp_drift = 1.0 + s[S_DRIFT_AMP] * w * ds;
            let pan = (s[S_PAN] * w).clamp(-1.0, 1.0);
            let (pl, pr_) = ((1.0 - pan).min(1.0), (1.0 + pan).min(1.0));
            for j in 0..len {
                let idx = i + j;
                d *= od;
                let pos_t = pos * SYNTH_TABLE_LEN as f64;
                let fl = pos_t.floor();
                let frac = (pos_t - fl) as f32;
                let i0 = (fl as usize) & MASK;
                let i1 = (i0 + 1) & MASK;
                let mut x = 0.0f32;
                let tabs = [t0, t1, t2, t3];
                for b in 0..SYNTH_BANDS {
                    let (target, k) = if released {
                        (0.0, rel[b])
                    } else {
                        (1.0 + over[b] * d, att[b])
                    };
                    e[b] += (target - e[b]) * k;
                    let tb = tabs[b];
                    let a = tb[i0];
                    x += (g[b] + dg[b] * (idx + 1) as f32) * e[b] * (a + (tb[i1] - a) * frac);
                }
                if noise_g > 1e-6 {
                    x += noise_svf.band(&self.noise_svf, white(&mut rng)) * noise_g * e[0].min(1.0);
                }
                if chiff_on {
                    x += chiff_svf.band(&self.chiff_svf, white(&mut rng)) * chiff_g * c;
                    c *= cd;
                    if c * chiff_g < 1e-6 {
                        chiff_on = false;
                    }
                }
                x *= amp_drift;
                l[idx] = x * pl;
                r[idx] = x * pr_;
                let pitch = match ctx.pitch {
                    Some(p) => p[idx] as f64,
                    None => 1.0,
                };
                pos += rate * step_factor * pitch;
                if !(0.0..1.0).contains(&pos) {
                    pos -= pos.floor();
                }
                if released
                    && !chiff_on
                    && e[0].max(e[1]).max(e[2]).max(e[3]) < 1e-4
                {
                    done = idx + 1;
                    break 'outer;
                }
            }
            i += len;
        }

        v.pos = pos;
        v.aux[A_E..A_E + 4].copy_from_slice(&e);
        v.aux[A_D] = d;
        v.aux[A_C] = c;
        v.aux[A_CHIFF_SVF] = chiff_svf.ic1;
        v.aux[A_CHIFF_SVF + 1] = chiff_svf.ic2;
        v.aux[A_NOISE_SVF] = noise_svf.ic1;
        v.aux[A_NOISE_SVF + 1] = noise_svf.ic2;
        v.aux[A_DRIFT] = dphi;
        v.aux_i[I_RNG] = rng;
        v.aux_i[I_CHIFF_ACTIVE] = chiff_on as u32;
        done
    }

    fn release_mode(&self) -> ReleaseMode {
        ReleaseMode::Source
    }

    fn release(&self, v: &mut VoiceState) {
        v.released = true;
        v.aux[A_D] = 0.0;
    }

    fn attack_ms(&self) -> f32 {
        0.0
    }

    fn bytes(&self) -> usize {
        std::mem::size_of::<SynthSource>() + self.tables.len() * 4
    }
}
