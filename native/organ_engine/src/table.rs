//! Looping single-cycle wavetable with linear interpolation.

use crate::source::{BlockCtx, ReleaseMode, Source, StartParams, VoiceState};

pub struct TableSource {
    data: Box<[f32]>,
    mask: usize,
    attack_ms: f32,
    release_ms: f32,
}

impl TableSource {
    /// `data` is one cycle; its length must be a power of two, at least 2.
    pub fn new(
        data: Box<[f32]>,
        attack_ms: f32,
        release_ms: f32,
    ) -> Result<TableSource, &'static str> {
        let len = data.len();
        if len < 2 || !len.is_power_of_two() {
            return Err("table length must be a power of two and at least 2");
        }
        Ok(TableSource {
            data,
            mask: len - 1,
            attack_ms,
            release_ms,
        })
    }
}

impl Source for TableSource {
    /// `pos` = `random` (phase in cycles, [0, 1)), `rate` = cycles per frame.
    fn start(&self, v: &mut VoiceState, p: &StartParams, random: f64) {
        v.pos = random;
        v.rate = p.rate;
    }

    fn render(&self, v: &mut VoiceState, ctx: &BlockCtx, l: &mut [f32], r: &mut [f32]) -> usize {
        let n = ctx.frames;
        let (l, r) = (&mut l[..n], &mut r[..n]);
        let data = &*self.data;
        let size = data.len() as f64;
        let mask = self.mask;
        let rate = v.rate;
        let mut phase = v.pos;
        let mut frame = |i: usize, phase: &mut f64, step: f64| {
            let pos = *phase * size;
            let i0f = pos.floor();
            let frac = (pos - i0f) as f32;
            let i0 = (i0f as usize) & mask;
            let a = data[i0];
            let b = data[(i0 + 1) & mask];
            let x = a + (b - a) * frac;
            l[i] = x;
            r[i] = x;
            *phase += step;
            // Keep the phase in [0, 1); handles steps over a cycle and negative pitch.
            if !(0.0..1.0).contains(&*phase) {
                *phase -= phase.floor();
            }
        };
        match ctx.pitch {
            None => {
                for i in 0..n {
                    frame(i, &mut phase, rate);
                }
            }
            Some(pitch) => {
                for (i, &p) in pitch[..n].iter().enumerate() {
                    frame(i, &mut phase, rate * p as f64);
                }
            }
        }
        v.pos = phase;
        n
    }

    fn release_mode(&self) -> ReleaseMode {
        ReleaseMode::Ramp {
            ms: self.release_ms,
        }
    }

    fn attack_ms(&self) -> f32 {
        self.attack_ms
    }

    fn bytes(&self) -> usize {
        std::mem::size_of_val(&*self.data)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::source::{BlockCtx, Source, StartParams, VoiceState};

    fn render(
        src: &TableSource,
        rate: f64,
        pitch: Option<&[f32]>,
        frames: usize,
    ) -> (Vec<f32>, Vec<f32>, usize) {
        let mut v = VoiceState::default();
        src.start(
            &mut v,
            &StartParams {
                rate,
                gain: 1.0,
                pan: 0.0,
                release_limit_ms: 0.0,
            },
            0.0,
        );
        let params = crate::params::ParamTable::new();
        let ctx = BlockCtx {
            sample_rate: 48000.0,
            frames,
            pitch,
            params: &params,
        };
        let mut l = vec![9.0; frames];
        let mut r = vec![9.0; frames];
        let n = src.render(&mut v, &ctx, &mut l, &mut r);
        (l, r, n)
    }

    #[test]
    fn rejects_non_power_of_two() {
        assert!(TableSource::new(vec![0.0; 3].into(), 8.0, 60.0).is_err());
        assert!(TableSource::new(vec![0.0; 1].into(), 8.0, 60.0).is_err());
        assert!(TableSource::new(vec![0.0; 4].into(), 8.0, 60.0).is_ok());
    }

    #[test]
    fn linear_interpolation_matches_python_kernel() {
        let src = TableSource::new(vec![0.0, 1.0, 0.0, -1.0].into(), 8.0, 60.0).unwrap();
        let (l, r, n) = render(&src, 0.125, None, 8);
        assert_eq!(n, 8);
        assert_eq!(l, vec![0.0, 0.5, 1.0, 0.5, 0.0, -0.5, -1.0, -0.5]);
        assert_eq!(r, l);
    }

    #[test]
    fn pitch_buffer_scales_the_step() {
        let src = TableSource::new(vec![0.0, 1.0, 0.0, -1.0].into(), 8.0, 60.0).unwrap();
        let pitch = [2.0f32; 4];
        let (l, r, n) = render(&src, 0.125, Some(&pitch), 4);
        assert_eq!(n, 4);
        assert_eq!(l, vec![0.0, 1.0, 0.0, -1.0]);
        assert_eq!(r, l);
    }

    #[test]
    fn start_sets_phase_and_rate_and_release_is_a_ramp() {
        let src = TableSource::new(vec![0.0; 8].into(), 5.0, 60.0).unwrap();
        let mut v = VoiceState::default();
        src.start(
            &mut v,
            &StartParams {
                rate: 0.01,
                gain: 1.0,
                pan: 0.0,
                release_limit_ms: 0.0,
            },
            0.25,
        );
        assert_eq!(v.pos, 0.25);
        assert_eq!(v.rate, 0.01);
        assert!(matches!(src.release_mode(), ReleaseMode::Ramp { ms } if ms == 60.0));
        assert_eq!(src.attack_ms(), 5.0);
        assert!(src.bytes() >= 8 * 4);
    }
}
