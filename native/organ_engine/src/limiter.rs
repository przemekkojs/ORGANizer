//! Stereo-linked peak limiter on the master output.

/// −1 dBFS.
pub const THRESHOLD: f32 = 0.891;
/// Release time constant.
pub const RELEASE_MS: f32 = 150.0;

pub struct Limiter {
    gain: f32,
    release_coef: f32,
    non_finite: bool,
}

fn release_coef(sample_rate: f32) -> f32 {
    1.0 - (-1000.0 / (RELEASE_MS * sample_rate.max(1.0))).exp()
}

impl Limiter {
    pub fn new(sample_rate: f32) -> Limiter {
        Limiter {
            gain: 1.0,
            release_coef: release_coef(sample_rate),
            non_finite: false,
        }
    }

    pub fn set_sample_rate(&mut self, sample_rate: f32) {
        self.release_coef = release_coef(sample_rate);
    }

    /// Limit `l`/`r` in place (same length). Non-finite samples become 0 (see
    /// `had_non_finite`). Instant attack: the gain drops to `THRESHOLD / peak`
    /// at once; it recovers towards 1 with the release time constant. The
    /// result is clamped to -1..=1. Returns true if the gain was reduced in
    /// this block.
    pub fn process(&mut self, l: &mut [f32], r: &mut [f32]) -> bool {
        let mut hit = false;
        let mut non_finite = false;
        let mut gain = self.gain;
        let coef = self.release_coef;
        for (a, b) in l.iter_mut().zip(r.iter_mut()) {
            let (mut x, mut y) = (*a, *b);
            if !x.is_finite() {
                x = 0.0;
                non_finite = true;
            }
            if !y.is_finite() {
                y = 0.0;
                non_finite = true;
            }
            gain += (1.0 - gain) * coef;
            let peak = x.abs().max(y.abs());
            if peak * gain > THRESHOLD {
                gain = THRESHOLD / peak;
                hit = true;
            }
            *a = (x * gain).clamp(-1.0, 1.0);
            *b = (y * gain).clamp(-1.0, 1.0);
        }
        self.gain = gain;
        self.non_finite = non_finite;
        hit
    }

    /// Whether the last `process` replaced a non-finite sample.
    pub fn had_non_finite(&self) -> bool {
        self.non_finite
    }

    pub fn gain(&self) -> f32 {
        self.gain
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn quiet_signal_passes_unchanged() {
        let mut lim = Limiter::new(48000.0);
        let mut l = vec![0.5f32; 64];
        let mut r = vec![-0.5f32; 64];
        assert!(!lim.process(&mut l, &mut r));
        assert!(l.iter().all(|&x| x == 0.5) && r.iter().all(|&x| x == -0.5));
    }

    #[test]
    fn peak_is_held_at_threshold_and_released_over_time() {
        let mut lim = Limiter::new(48000.0);
        let mut l = vec![2.0f32; 16];
        let mut r = vec![0.0f32; 16];
        assert!(lim.process(&mut l, &mut r));
        assert!(l.iter().all(|&x| (x - THRESHOLD).abs() < 1e-6));
        // Linked: the right channel gets the same gain.
        let mut l = vec![0.0f32; 1];
        let mut r = vec![1.0f32; 1];
        lim.process(&mut l, &mut r);
        assert!(r[0] < 0.5);
        // One time constant (150 ms) of silence: 1 - g shrinks by about 1/e.
        let before = 1.0 - lim.gain();
        let mut l = vec![0.0f32; 7200];
        let mut r = vec![0.0f32; 7200];
        assert!(!lim.process(&mut l, &mut r));
        let ratio = (1.0 - lim.gain()) / before;
        assert!((ratio - (-1.0f32).exp()).abs() < 0.01, "{ratio}");
    }

    #[test]
    fn non_finite_samples_become_zero() {
        let mut lim = Limiter::new(48000.0);
        let mut l = vec![f32::NAN, 0.25, f32::INFINITY];
        let mut r = vec![0.25, f32::NEG_INFINITY, 0.25];
        lim.process(&mut l, &mut r);
        assert!(lim.had_non_finite());
        assert_eq!(l, vec![0.0, 0.25, 0.0]);
        assert_eq!(r, vec![0.25, 0.0, 0.25]);
        assert_eq!(lim.gain(), 1.0);
        let mut l = vec![0.1f32; 3];
        let mut r = vec![0.1f32; 3];
        lim.process(&mut l, &mut r);
        assert!(!lim.had_non_finite());
    }
}
