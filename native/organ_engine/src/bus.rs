//! Output buses (one per keyboard): tremolo, swell and gain.

use crate::svf::{Svf, SvfCoefs};
use crate::BLOCK;

/// Gain smoothing time.
pub const GAIN_RAMP_MS: f32 = 10.0;

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
#[repr(u32)]
pub enum BusParam {
    /// Linear, 0..=4.
    Gain = 0,
    /// Linear, 0..=1.
    SwellGain = 1,
    /// Hz, 20..=0.49 * sample rate.
    SwellCutoff = 2,
    /// 0..=1, mix of the low-pass into the bus (0 = bypass).
    SwellWet = 3,
    /// On from 0.5.
    TremoloOn = 4,
    /// Hz, 0.5..=15.
    TremoloRate = 5,
    /// Peak pitch deviation in cents, 0..=100.
    TremoloPitch = 6,
    /// Peak amplitude deviation, 0..=0.9.
    TremoloAmp = 7,
    /// 0..=1, depth of the tone dip.
    TremoloTone = 8,
}

impl BusParam {
    pub fn from_index(i: u32) -> Option<BusParam> {
        use BusParam::*;
        const ALL: [BusParam; 9] = [
            Gain,
            SwellGain,
            SwellCutoff,
            SwellWet,
            TremoloOn,
            TremoloRate,
            TremoloPitch,
            TremoloAmp,
            TremoloTone,
        ];
        ALL.get(i as usize).copied()
    }
}

/// A stereo gain that moves to a new value linearly over `GAIN_RAMP_MS`, so
/// changes never click (bus gain, master volume).
pub struct SmoothedGain {
    gain: f32,
    target: f32,
    step: f32,
    sample_rate: f32,
}

impl SmoothedGain {
    pub fn new(gain: f32, sample_rate: f32) -> SmoothedGain {
        SmoothedGain {
            gain,
            target: gain,
            step: 0.0,
            sample_rate: sample_rate.max(1.0),
        }
    }

    /// Ramp from the current gain to `target`; non-finite values are ignored.
    pub fn set(&mut self, target: f32) {
        if !target.is_finite() {
            return;
        }
        self.target = target;
        self.step = (self.target - self.gain) / (GAIN_RAMP_MS * 0.001 * self.sample_rate).max(1.0);
    }

    /// A ramp in progress keeps its remaining time in milliseconds.
    pub fn set_sample_rate(&mut self, sample_rate: f32) {
        let ratio = self.sample_rate / sample_rate.max(1.0);
        self.sample_rate = sample_rate.max(1.0);
        self.step *= ratio;
    }

    /// Multiply `l`/`r` in place, advancing the ramp one step per frame.
    pub fn process(&mut self, l: &mut [f32], r: &mut [f32]) {
        if self.step == 0.0 {
            let g = self.gain;
            if g != 1.0 {
                for (a, b) in l.iter_mut().zip(r.iter_mut()) {
                    *a *= g;
                    *b *= g;
                }
            }
            return;
        }
        let (mut gain, mut step, target) = (self.gain, self.step, self.target);
        // Snap within half a step, so f32 rounding never leaves a residue.
        let snap = 0.5 * step.abs();
        for (a, b) in l.iter_mut().zip(r.iter_mut()) {
            if step != 0.0 {
                gain += step;
                if (target - gain) * step.signum() <= snap {
                    gain = target;
                    step = 0.0;
                }
            }
            *a *= gain;
            *b *= gain;
        }
        self.gain = gain;
        self.step = step;
    }
}

/// One-pole time constant of the swell gain, cutoff and wet mix.
pub const SWELL_SMOOTH_MS: f32 = 30.0;
/// Linear tremolo depth ramps.
pub const TREMOLO_ON_MS: f32 = 250.0;
pub const TREMOLO_OFF_MS: f32 = 150.0;
/// Low-pass of the tremolo tone dip.
pub const TREMOLO_TONE_HZ: f32 = 2500.0;
/// No resonance peak.
pub const SWELL_Q: f32 = 0.5;
/// Frames between recomputations of the swell filter coefficients.
pub const COEF_CHUNK: usize = 32;

/// One step of a one-pole smoother, snapping once within `eps`. The state is
/// `f64` so that small steps near the target do not round away.
fn approach(value: &mut f64, target: f64, k: f64, eps: f64) {
    *value += (target - *value) * k;
    if (target - *value).abs() < eps {
        *value = target;
    }
}

/// Swell low-pass mix and gain.
struct Swell {
    gain: f64,
    gain_target: f64,
    cutoff: f64,
    cutoff_target: f64,
    wet: f64,
    wet_target: f64,
    /// Per-sample smoothing coefficient.
    k: f64,
    l: Svf,
    r: Svf,
}

impl Swell {
    fn process(&mut self, l: &mut [f32], r: &mut [f32], sample_rate: f32) {
        let k = self.k;
        // k for a whole chunk of `n` samples.
        let chunk_k = |n: usize| 1.0 - (1.0 - k).powi(n as i32);
        if self.wet == 0.0 && self.wet_target == 0.0 {
            approach(&mut self.cutoff, self.cutoff_target, chunk_k(l.len()), 0.01);
        } else {
            if self.wet == 0.0 {
                self.l.reset();
                self.r.reset();
            }
            for (l, r) in l.chunks_mut(COEF_CHUNK).zip(r.chunks_mut(COEF_CHUNK)) {
                approach(&mut self.cutoff, self.cutoff_target, chunk_k(l.len()), 0.01);
                let c = SvfCoefs::new(self.cutoff as f32, SWELL_Q, sample_rate);
                for (a, b) in l.iter_mut().zip(r.iter_mut()) {
                    approach(&mut self.wet, self.wet_target, k, 1e-6);
                    let w = self.wet as f32;
                    *a += w * (self.l.low(&c, *a) - *a);
                    *b += w * (self.r.low(&c, *b) - *b);
                }
            }
        }
        if self.gain != 1.0 || self.gain_target != 1.0 {
            for (a, b) in l.iter_mut().zip(r.iter_mut()) {
                approach(&mut self.gain, self.gain_target, k, 1e-6);
                let g = self.gain as f32;
                *a *= g;
                *b *= g;
            }
        }
    }
}

/// Tremolo: one LFO moving pitch, amplitude and tone together.
struct Tremolo {
    on: bool,
    /// Ramps between 0 and 1.
    depth: f32,
    rate: f32,
    pitch_cents: f32,
    amp: f32,
    tone: f32,
    phase: f64,
    /// Depth and depth * LFO of each frame of the prepared block.
    depths: Box<[f32; BLOCK]>,
    wave: Box<[f32; BLOCK]>,
    /// One-pole coefficient and state of the tone low-pass.
    lp_k: f32,
    lp_l: f32,
    lp_r: f32,
}

pub struct Bus {
    gain: SmoothedGain,
    swell: Swell,
    tremolo: Tremolo,
    /// Per-frame pitch factor for `BlockCtx.pitch`, filled by `prepare`.
    pitch: Box<[f32; BLOCK]>,
    pitch_active: bool,
    sample_rate: f32,
}

impl Bus {
    pub fn new(sample_rate: f32) -> Bus {
        let mut bus = Bus {
            gain: SmoothedGain::new(1.0, sample_rate),
            swell: Swell {
                gain: 1.0,
                gain_target: 1.0,
                cutoff: 20000.0,
                cutoff_target: 20000.0,
                wet: 0.0,
                wet_target: 0.0,
                k: 0.0,
                l: Svf::default(),
                r: Svf::default(),
            },
            tremolo: Tremolo {
                on: false,
                depth: 0.0,
                rate: 5.6,
                pitch_cents: 10.0,
                amp: 0.18,
                tone: 0.15,
                phase: 0.0,
                depths: Box::new([0.0; BLOCK]),
                wave: Box::new([0.0; BLOCK]),
                lp_k: 0.0,
                lp_l: 0.0,
                lp_r: 0.0,
            },
            pitch: Box::new([1.0; BLOCK]),
            pitch_active: false,
            sample_rate: 1.0,
        };
        bus.set_sample_rate(sample_rate);
        bus
    }

    /// Non-finite values are ignored; the rest are clamped to the range of
    /// the parameter (`BusParam`).
    pub fn set_param(&mut self, param: BusParam, value: f32) {
        if !value.is_finite() {
            return;
        }
        let unit = value.clamp(0.0, 1.0);
        match param {
            BusParam::Gain => self.gain.set(value.clamp(0.0, 4.0)),
            BusParam::SwellGain => self.swell.gain_target = unit as f64,
            BusParam::SwellCutoff => {
                let top = (0.49 * self.sample_rate).max(20.0);
                self.swell.cutoff_target = value.clamp(20.0, top) as f64;
            }
            BusParam::SwellWet => self.swell.wet_target = unit as f64,
            BusParam::TremoloOn => self.tremolo.on = value >= 0.5,
            BusParam::TremoloRate => self.tremolo.rate = value.clamp(0.5, 15.0),
            BusParam::TremoloPitch => self.tremolo.pitch_cents = value.clamp(0.0, 100.0),
            BusParam::TremoloAmp => self.tremolo.amp = value.clamp(0.0, 0.9),
            BusParam::TremoloTone => self.tremolo.tone = unit,
        }
    }

    /// Recompute every coefficient, keeping the filter state. A ramp in
    /// progress keeps its remaining time in milliseconds.
    pub fn set_sample_rate(&mut self, sample_rate: f32) {
        let sample_rate = sample_rate.max(1.0);
        self.sample_rate = sample_rate;
        self.gain.set_sample_rate(sample_rate);
        self.swell.k = 1.0 - (-1.0 / (SWELL_SMOOTH_MS as f64 * 0.001 * sample_rate as f64)).exp();
        self.tremolo.lp_k = 1.0 - (-std::f32::consts::TAU * TREMOLO_TONE_HZ / sample_rate).exp();
    }

    /// Advance the tremolo over the next `frames` (≤ `BLOCK`) and fill the
    /// pitch buffer.
    pub fn prepare(&mut self, frames: usize) {
        debug_assert!(frames <= BLOCK);
        let t = &mut self.tremolo;
        self.pitch_active = t.on || t.depth > 0.0;
        if !self.pitch_active {
            return;
        }
        let ms = if t.on { TREMOLO_ON_MS } else { -TREMOLO_OFF_MS };
        let step = 1.0 / (ms * 0.001 * self.sample_rate);
        let advance = t.rate as f64 / self.sample_rate as f64;
        let octaves = t.pitch_cents / 1200.0;
        for i in 0..frames {
            t.depth = (t.depth + step).clamp(0.0, 1.0);
            // Snap within half a step, so rounding never stretches a ramp.
            if t.depth < -0.5 * step {
                t.depth = 0.0;
            }
            let wave = t.depth * (std::f64::consts::TAU * t.phase).sin() as f32;
            t.depths[i] = t.depth;
            t.wave[i] = wave;
            self.pitch[i] = (octaves * wave).exp2();
            t.phase = (t.phase + advance).fract();
            if !t.on && t.depth == 0.0 {
                t.phase = 0.0;
            }
        }
    }

    /// The pitch buffer for `BlockCtx.pitch`, `None` while the tremolo depth
    /// is 0 and not ramping.
    pub fn pitch(&self, frames: usize) -> Option<&[f32]> {
        self.pitch_active.then(|| &self.pitch[..frames])
    }

    /// Apply tremolo, swell and gain to the bus sum in place. While the
    /// tremolo runs, `l`/`r` are the frames of the last `prepare`.
    pub fn process(&mut self, l: &mut [f32], r: &mut [f32]) {
        let t = &mut self.tremolo;
        if self.pitch_active {
            let frames = t.wave.iter().zip(t.depths.iter());
            for ((a, b), (&wave, &depth)) in l.iter_mut().zip(r.iter_mut()).zip(frames) {
                let amp = 1.0 + t.amp * wave;
                *a *= amp;
                *b *= amp;
                // Darkest at the trough of the LFO.
                let dip = t.tone * 0.5 * (depth - wave);
                t.lp_l += t.lp_k * (*a - t.lp_l);
                t.lp_r += t.lp_k * (*b - t.lp_r);
                *a += dip * (t.lp_l - *a);
                *b += dip * (t.lp_r - *b);
            }
        } else {
            (t.lp_l, t.lp_r) = (0.0, 0.0);
        }
        self.swell.process(l, r, self.sample_rate);
        self.gain.process(l, r);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn non_finite_gain_is_ignored() {
        let mut bus = Bus::new(48000.0);
        bus.set_param(BusParam::Gain, f32::NAN);
        let mut l = vec![0.5f32; 8];
        let mut r = vec![0.5f32; 8];
        bus.process(&mut l, &mut r);
        assert!(l.iter().all(|&x| x == 0.5));
    }

    #[test]
    fn default_gain_is_unity_and_no_pitch() {
        let mut bus = Bus::new(48000.0);
        bus.prepare(64);
        assert!(bus.pitch(64).is_none());
        let mut l = vec![0.3f32; 64];
        let mut r = vec![0.4f32; 64];
        bus.process(&mut l, &mut r);
        assert!(l.iter().all(|&x| x == 0.3) && r.iter().all(|&x| x == 0.4));
    }

    #[test]
    fn gain_ramps_linearly_over_ten_ms() {
        let mut bus = Bus::new(48000.0);
        bus.set_param(BusParam::Gain, 0.5);
        let mut l = vec![1.0f32; 600];
        let mut r = vec![1.0f32; 600];
        bus.process(&mut l, &mut r);
        assert!((l[0] - (1.0 - 0.5 / 480.0)).abs() < 1e-6);
        assert!((l[239] - 0.75).abs() < 1e-4);
        assert!(l[479..].iter().all(|&x| x == 0.5));
        assert_eq!(l, r);
    }

    #[test]
    fn sample_rate_change_keeps_ramp_time() {
        let mut bus = Bus::new(48000.0);
        bus.set_param(BusParam::Gain, 0.0);
        let mut l = vec![1.0f32; 240];
        let mut r = vec![1.0f32; 240];
        bus.process(&mut l, &mut r); // halfway
        bus.set_sample_rate(96000.0);
        let mut l = vec![1.0f32; 481];
        let mut r = vec![1.0f32; 481];
        bus.process(&mut l, &mut r); // 5 ms left = 480 frames
        assert!(l[478] > 0.0);
        assert_eq!(l[480], 0.0);
    }

    #[test]
    fn table_source_follows_the_pitch_buffer() {
        let mut bus = Bus::new(48000.0);
        bus.set_param(BusParam::TremoloPitch, 100.0);
        bus.set_param(BusParam::TremoloOn, 1.0);
        let mut top = 1.0f32;
        for block in 0..100 {
            bus.prepare(BLOCK);
            let pitch = bus.pitch(BLOCK).unwrap();
            // Past the 250 ms ramp (12000 frames).
            if block >= 12 {
                top = pitch.iter().fold(top, |m, &p| m.max(p));
            }
        }
        assert!((top - (100.0f32 / 1200.0).exp2()).abs() < 1e-5, "{top}");
    }
}
