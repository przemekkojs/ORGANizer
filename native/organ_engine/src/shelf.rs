//! Stereo shelf filters (RBJ cookbook) with a smoothed gain and frequency.

use crate::bus::{COEF_CHUNK, SWELL_SMOOTH_MS};

#[derive(Clone, Copy)]
pub enum ShelfKind {
    Low,
    High,
}

pub struct Shelf {
    kind: ShelfKind,
    hz: f32,
    hz_target: f32,
    /// RBJ slope S: 1 is the steepest without a bump, lower is gentler.
    slope: f32,
    db: f32,
    target: f32,
    /// Transposed direct form II states, left and right.
    z: [[f32; 2]; 2],
}

impl Shelf {
    pub fn new(kind: ShelfKind, hz: f32) -> Shelf {
        Shelf::with_slope(kind, hz, 1.0)
    }

    pub fn with_slope(kind: ShelfKind, hz: f32, slope: f32) -> Shelf {
        Shelf {
            kind,
            hz,
            hz_target: hz,
            slope,
            db: 0.0,
            target: 0.0,
            z: [[0.0; 2]; 2],
        }
    }

    pub fn set(&mut self, db: f32) {
        self.target = db.clamp(-24.0, 24.0);
    }

    pub fn set_hz(&mut self, hz: f32) {
        self.hz_target = hz.clamp(20.0, 20_000.0);
    }

    /// `[b0, b1, b2, a1, a2]`, normalised by a0.
    fn coefficients(&self, sample_rate: f32) -> [f32; 5] {
        let a = 10f32.powf(self.db / 40.0);
        let w = std::f32::consts::TAU * self.hz.min(0.45 * sample_rate) / sample_rate;
        let (sin, cos) = w.sin_cos();
        // 2 * sqrt(A) * alpha.
        let k = a.sqrt() * sin * ((a + 1.0 / a) * (1.0 / self.slope - 1.0) + 2.0).sqrt();
        // The high shelf is the low shelf with the signs of cos and b1/a1 turned.
        let s = match self.kind {
            ShelfKind::Low => 1.0,
            ShelfKind::High => -1.0,
        };
        let c = s * cos;
        let b0 = a * ((a + 1.0) - (a - 1.0) * c + k);
        let b1 = s * 2.0 * a * ((a - 1.0) - (a + 1.0) * c);
        let b2 = a * ((a + 1.0) - (a - 1.0) * c - k);
        let a0 = (a + 1.0) + (a - 1.0) * c + k;
        let a1 = s * -2.0 * ((a - 1.0) + (a + 1.0) * c);
        let a2 = (a + 1.0) + (a - 1.0) * c - k;
        [b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0]
    }

    /// Filter in place; does nothing while the gain is 0 dB and stays there.
    pub fn process(&mut self, l: &mut [f32], r: &mut [f32], sample_rate: f32) {
        if self.db == 0.0 && self.target == 0.0 {
            self.z = [[0.0; 2]; 2];
            self.hz = self.hz_target;
            return;
        }
        for (l, r) in l.chunks_mut(COEF_CHUNK).zip(r.chunks_mut(COEF_CHUNK)) {
            if self.db != self.target {
                let tau = SWELL_SMOOTH_MS * 0.001 * sample_rate;
                self.db += (self.target - self.db) * (1.0 - (-(l.len() as f32) / tau).exp());
                if (self.target - self.db).abs() < 0.01 {
                    self.db = self.target;
                }
            }
            if self.hz != self.hz_target {
                let tau = SWELL_SMOOTH_MS * 0.001 * sample_rate;
                let k = 1.0 - (-(l.len() as f32) / tau).exp();
                self.hz *= (self.hz_target / self.hz).powf(k);
                if (self.hz_target / self.hz - 1.0).abs() < 0.001 {
                    self.hz = self.hz_target;
                }
            }
            let [b0, b1, b2, a1, a2] = self.coefficients(sample_rate);
            for (channel, z) in [l, r].into_iter().zip(self.z.iter_mut()) {
                for x in channel.iter_mut() {
                    let y = b0 * *x + z[0];
                    z[0] = b1 * *x - a1 * y + z[1];
                    z[1] = b2 * *x - a2 * y;
                    *x = y;
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const SR: f32 = 48_000.0;

    fn level(cut: f32, hz: f32) -> f32 {
        let mut shelf = Shelf::with_slope(ShelfKind::High, 3000.0, 0.5);
        shelf.set(-cut);
        let x: Vec<f32> = (0..96_000)
            .map(|i| (std::f32::consts::TAU * hz * i as f32 / SR).sin())
            .collect();
        let (mut l, mut r) = (x.clone(), x.clone());
        shelf.process(&mut l, &mut r, SR);
        let rms = |v: &[f32]| (v.iter().map(|s| (s * s) as f64).sum::<f64>() / v.len() as f64).sqrt();
        (20.0 * (rms(&l[48_000..]) / rms(&x[48_000..])).log10()) as f32
    }

    #[test]
    fn treble_cut_is_gentle() {
        assert!(level(12.0, 200.0).abs() < 0.5);
        assert!((level(12.0, 3000.0) + 6.0).abs() < 0.7);
        assert!((level(12.0, 16_000.0) + 12.0).abs() < 1.5);
        assert_eq!(level(0.0, 3000.0), 0.0);
    }
}
