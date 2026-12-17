//! Topology-preserving state variable filter (Zavalishin / Cytomic).

#[derive(Clone, Copy, Default)]
pub struct SvfCoefs {
    pub a1: f32,
    pub a2: f32,
    pub a3: f32,
}

impl SvfCoefs {
    /// `fc` is clamped to [10, 0.49 * `sample_rate`].
    pub fn new(fc: f32, q: f32, sample_rate: f32) -> SvfCoefs {
        let fc = fc.min(0.49 * sample_rate).max(10.0);
        let g = (std::f32::consts::PI * fc / sample_rate).tan();
        let k = 1.0 / q;
        let a1 = 1.0 / (1.0 + g * (g + k));
        let a2 = g * a1;
        SvfCoefs { a1, a2, a3: g * a2 }
    }
}

#[derive(Clone, Copy, Default)]
pub struct Svf {
    pub ic1: f32,
    pub ic2: f32,
}

impl Svf {
    /// Advance one sample; returns (band, low).
    fn tick(&mut self, c: &SvfCoefs, x: f32) -> (f32, f32) {
        let v3 = x - self.ic2;
        let v1 = c.a1 * self.ic1 + c.a2 * v3;
        let v2 = self.ic2 + c.a2 * self.ic1 + c.a3 * v3;
        self.ic1 = 2.0 * v1 - self.ic1;
        self.ic2 = 2.0 * v2 - self.ic2;
        (v1, v2)
    }

    pub fn low(&mut self, c: &SvfCoefs, x: f32) -> f32 {
        self.tick(c, x).1
    }

    pub fn band(&mut self, c: &SvfCoefs, x: f32) -> f32 {
        self.tick(c, x).0
    }

    pub fn reset(&mut self) {
        *self = Svf::default();
    }
}
