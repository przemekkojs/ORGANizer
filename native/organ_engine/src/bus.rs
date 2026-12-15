//! Output buses (one per keyboard later): gain now, the plan 2 modulation hook.

use crate::BLOCK;

/// Gain smoothing time.
pub const GAIN_RAMP_MS: f32 = 10.0;

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
#[repr(u8)]
pub enum BusParam {
    Gain = 0,
}

pub struct Bus {
    gain: f32,
    target: f32,
    step: f32,
    sample_rate: f32,
    /// Per-frame pitch factor for `BlockCtx.pitch`; filled by `prepare` once a
    /// bus modulates pitch (plan 2). Nothing does in plan 1.
    pitch: Box<[f32; BLOCK]>,
    pitch_active: bool,
}

impl Bus {
    pub fn new(sample_rate: f32) -> Bus {
        Bus {
            gain: 1.0,
            target: 1.0,
            step: 0.0,
            sample_rate: sample_rate.max(1.0),
            pitch: Box::new([1.0; BLOCK]),
            pitch_active: false,
        }
    }

    fn ramp_step(&self) -> f32 {
        (self.target - self.gain) / (GAIN_RAMP_MS * 0.001 * self.sample_rate).max(1.0)
    }

    /// Non-finite values are ignored; gain is at least 0.
    pub fn set_param(&mut self, param: BusParam, value: f32) {
        if !value.is_finite() {
            return;
        }
        match param {
            BusParam::Gain => {
                self.target = value.max(0.0);
                self.step = self.ramp_step();
            }
        }
    }

    /// A ramp in progress keeps its remaining time in milliseconds.
    pub fn set_sample_rate(&mut self, sample_rate: f32) {
        let ratio = self.sample_rate / sample_rate.max(1.0);
        self.sample_rate = sample_rate.max(1.0);
        self.step *= ratio;
    }

    /// Fill the per-frame modulation for the next `frames` (≤ `BLOCK`).
    pub fn prepare(&mut self, frames: usize) {
        debug_assert!(frames <= BLOCK);
    }

    /// The pitch buffer for `BlockCtx.pitch`, `None` when the bus does not
    /// modulate pitch (always in plan 1).
    pub fn pitch(&self, frames: usize) -> Option<&[f32]> {
        self.pitch_active.then(|| &self.pitch[..frames])
    }

    /// Apply the bus to its stereo sum in place.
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

#[cfg(test)]
mod tests {
    use super::*;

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
}
