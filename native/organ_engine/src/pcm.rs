//! A mono buffer played once or in a loop (percussion, the Zimbelstern);
//! in every feature set.

use crate::source::{BlockCtx, ReleaseMode, Source, StartParams, VoiceState};

pub struct PcmSource {
    data: Box<[f32]>,
    sample_rate: f32,
    looped: bool,
    /// `None`: a key up is ignored and the buffer rings out.
    release_ms: Option<f32>,
}

impl PcmSource {
    /// `sample_rate` is the buffer's own; the start rate is a pitch ratio.
    pub fn new(
        data: Box<[f32]>,
        sample_rate: f32,
        looped: bool,
        release_ms: Option<f32>,
    ) -> Result<PcmSource, &'static str> {
        if data.is_empty() || !data.iter().all(|x| x.is_finite()) {
            return Err("samples must be finite and not empty");
        }
        if !(sample_rate.is_finite() && sample_rate > 0.0) {
            return Err("rate must be positive");
        }
        if release_ms.is_some_and(|ms| !(ms.is_finite() && ms >= 0.0)) {
            return Err("release_ms must be finite and not negative");
        }
        if looped && release_ms.is_none() {
            return Err("a loop needs a release_ms, or it would never end");
        }
        Ok(PcmSource { data, sample_rate, looped, release_ms })
    }
}

impl Source for PcmSource {
    fn start(&self, v: &mut VoiceState, p: &StartParams, _random: f64) {
        v.pos = 0.0;
        v.rate = p.rate.max(0.0);
    }

    fn render(&self, v: &mut VoiceState, ctx: &BlockCtx, l: &mut [f32], r: &mut [f32]) -> usize {
        let data = &*self.data;
        let len = data.len() as f64;
        let step = v.rate * f64::from(self.sample_rate) / f64::from(ctx.sample_rate.max(1.0));
        let mut pos = v.pos;
        let mut n = 0;
        while n < ctx.frames {
            if pos >= len {
                if !self.looped {
                    break;
                }
                pos %= len;
            }
            let i = pos as usize;
            let frac = (pos - i as f64) as f32;
            let a = data[i];
            let b = match data.get(i + 1) {
                Some(&next) => next,
                None if self.looped => data[0],
                None => 0.0,
            };
            let x = a + (b - a) * frac;
            l[n] = x;
            r[n] = x;
            pos += step * ctx.pitch.map_or(1.0, |pitch| f64::from(pitch[n]));
            n += 1;
        }
        v.pos = pos;
        n
    }

    fn release_mode(&self) -> ReleaseMode {
        match self.release_ms {
            Some(ms) => ReleaseMode::Ramp { ms },
            None => ReleaseMode::Source,
        }
    }

    fn bytes(&self) -> usize {
        std::mem::size_of_val(&*self.data)
    }
}
