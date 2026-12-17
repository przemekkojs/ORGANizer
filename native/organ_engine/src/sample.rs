//! Sample playback: cubic interpolation, seamless loop and a phase-aligned
//! release crossfade. Nothing here allocates, frees or locks on the audio
//! thread; all buffers are built on the control side.

use crate::sample_load::SampleError;
use crate::sample_mem::{LockOutcome, SampleMemory};
use crate::source::{BlockCtx, ReleaseMode, Source, StartParams, VoiceState};

pub const SAMPLE_ATTACK_MS: f32 = 1.0;
pub const NO_RELEASE_FADE_MS: f32 = 100.0;
pub const RELEASE_XFADE_DEFAULT_MS: f32 = 30.0;
pub const RELEASE_XFADE_MIN_MS: f32 = 10.0;
pub const RELEASE_XFADE_MAX_MS: f32 = 200.0;
pub const ALIGN_BUCKETS: usize = 32;
pub const ALIGN_MAX_FRAMES: usize = 4096;

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Storage {
    I16,
    I24,
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Interp {
    Linear,
    Cubic,
}

pub const INTERPOLATION: Interp = Interp::Cubic;

const SUSTAIN: u32 = 0;
const XFADE: u32 = 1;
const RELEASE: u32 = 2;

pub struct SampleParts<'a> {
    pub channels: usize,
    pub attack: &'a [f32],
    pub loop_range: Option<(usize, usize)>,
    pub loop_xfade: usize,
    pub release: Option<&'a [f32]>,
    pub release_rate_mul: f32,
    pub release_xfade_ms: f32,
    pub period: Option<f32>,
    pub storage: Storage,
    pub lock: bool,
}

#[derive(Clone, Copy, Debug)]
struct Segment {
    base: u32,
    len: u32,
}

pub struct SampleSource {
    mem: SampleMemory,
    channels: usize,
    storage: Storage,
    attack: Segment,
    loop_range: Option<(f64, f64)>,
    release: Option<Segment>,
    release_rate_mul: f64,
    release_xfade_ms: f32,
    align: Option<[u32; 2 * ALIGN_BUCKETS]>,
    attack_peak: f32,
}

/// Duplicates mono frames to stereo (or leaves the data as it is).
pub fn to_channels(data: &[f32], from: usize, to: usize) -> Vec<f32> {
    if from == to {
        return data.to_vec();
    }
    if from == 1 && to == 2 {
        let mut out = Vec::with_capacity(data.len() * 2);
        for &v in data {
            out.push(v);
            out.push(v);
        }
        return out;
    }
    // stereo -> mono (average); not used by the loader, kept total.
    data.chunks_exact(2).map(|f| 0.5 * (f[0] + f[1])).collect()
}

fn round_up_4k(n: usize) -> usize {
    n.div_ceil(4096) * 4096
}

fn bucket(y: f32, peak: f32) -> usize {
    let b = ((y / peak + 1.0) * 0.5 * ALIGN_BUCKETS as f32).floor();
    if b.is_nan() {
        0
    } else {
        (b.max(0.0) as usize).min(ALIGN_BUCKETS - 1)
    }
}

struct Writer<'a> {
    buf: &'a mut [u8],
    storage: Storage,
    channels: usize,
}

impl Writer<'_> {
    fn put(&mut self, frame: usize, c: usize, v: f32) {
        let s = frame * self.channels + c;
        match self.storage {
            Storage::I16 => {
                let q = (v * 32768.0).round().clamp(-32768.0, 32767.0) as i16;
                self.buf[s * 2..s * 2 + 2].copy_from_slice(&q.to_le_bytes());
            }
            Storage::I24 => {
                let q = (v * 8388608.0).round().clamp(-8388608.0, 8388607.0) as i32;
                self.buf[s * 3..s * 3 + 3].copy_from_slice(&q.to_le_bytes()[..3]);
            }
        }
    }
    fn put_frame(&mut self, frame: usize, src: &[f32]) {
        for c in 0..self.channels {
            self.put(frame, c, src[c]);
        }
    }
}

pub fn build_sample(parts: &SampleParts) -> Result<(SampleSource, LockOutcome), SampleError> {
    let ch = parts.channels;
    if ch != 1 && ch != 2 {
        return Err(SampleError::Format("channels must be 1 or 2".into()));
    }
    if parts.attack.len() % ch != 0 || parts.attack.is_empty() {
        return Err(SampleError::Format("empty or ragged attack".into()));
    }
    let na = parts.attack.len() / ch;
    let mut attack = parts.attack.to_vec();
    let mut loop_range = parts.loop_range;
    if let Some((ls, le)) = loop_range {
        if le <= ls || le > na {
            return Err(SampleError::Format("bad loop range".into()));
        }
    }
    // Loop crossfade bake.
    if let Some((ls, le)) = loop_range {
        let n = parts.loop_xfade.min(ls).min((le - ls) / 2);
        for i in 0..n {
            let g = (i + 1) as f32 / n as f32;
            for c in 0..ch {
                let a = (le - n + i) * ch + c;
                let b = (ls - n + i) * ch + c;
                attack[a] = (1.0 - g) * attack[a] + g * attack[b];
            }
        }
    }
    let release_data: Option<&[f32]> = parts.release.filter(|r| !r.is_empty());
    if let Some(r) = release_data {
        if r.len() % ch != 0 {
            return Err(SampleError::Format("ragged release".into()));
        }
    }
    let nr = release_data.map_or(0, |r| r.len() / ch);

    let frame_bytes = ch * match parts.storage {
        Storage::I16 => 2,
        Storage::I24 => 3,
    };
    let total_frames = 1 + na + 3 + 1 + nr + 3;
    let bytes = round_up_4k(total_frames * frame_bytes + 8);
    let mut mem = SampleMemory::alloc(bytes)?;
    {
        let mut w = Writer { buf: mem.as_mut_slice(), storage: parts.storage, channels: ch };
        let frame = |data: &[f32], i: usize| -> [f32; 2] {
            let mut f = [0.0f32; 2];
            f[..ch].copy_from_slice(&data[i * ch..i * ch + ch]);
            f
        };
        w.put_frame(0, &frame(&attack, 0));
        for i in 0..na {
            w.put_frame(1 + i, &frame(&attack, i));
        }
        if let Some((ls, le)) = loop_range {
            for k in 0..3 {
                let src = (ls + k).min(le - 1);
                w.put_frame(1 + na + k, &frame(&attack, src));
            }
        }
        if let Some(r) = release_data {
            let rbase = 1 + na + 3 + 1;
            w.put_frame(rbase - 1, &frame(r, 0));
            for i in 0..nr {
                w.put_frame(rbase + i, &frame(r, i));
            }
        }
    }
    let attack_seg = Segment { base: 1, len: na as u32 };
    let release_seg = release_data.map(|_| Segment { base: (1 + na + 3 + 1) as u32, len: nr as u32 });

    let mono = |data: &[f32], i: usize| -> f32 {
        if ch == 1 {
            data[i]
        } else {
            0.5 * (data[2 * i] + data[2 * i + 1])
        }
    };
    // Peak of the loop region (else the whole attack).
    let (p0, p1) = loop_range.unwrap_or((0, na));
    let mut attack_peak = (p0..p1).fold(0.0f32, |m, i| m.max(mono(&attack, i).abs()));
    if attack_peak <= 0.0 {
        attack_peak = 1.0;
    }

    // Alignment table.
    let mut align = None;
    if let (Some(p), Some(r)) = (parts.period, release_data) {
        if p.is_finite() && p > 0.0 && nr as f32 >= 2.0 * p {
            let region = ((2.0 * p).ceil() as usize).min(nr / 2).min(ALIGN_MAX_FRAMES);
            let peak_r = (0..region).fold(0.0f32, |m, i| m.max(mono(r, i).abs()));
            if peak_r > 0.0 && region >= 2 {
                const EMPTY: u32 = u32::MAX;
                let mut t = [EMPTY; 2 * ALIGN_BUCKETS];
                for i in 0..region - 1 {
                    let y0 = mono(r, i);
                    let y1 = mono(r, i + 1);
                    let slope = (y1 >= y0) as usize;
                    let slot = slope * ALIGN_BUCKETS + bucket(y0, peak_r);
                    if t[slot] == EMPTY {
                        t[slot] = i as u32;
                    }
                }
                for slope in 0..2 {
                    let row = slope * ALIGN_BUCKETS;
                    let filled: Vec<usize> = (0..ALIGN_BUCKETS).filter(|&b| t[row + b] != EMPTY).collect();
                    if filled.is_empty() {
                        continue;
                    }
                    for b in 0..ALIGN_BUCKETS {
                        if t[row + b] == EMPTY {
                            let near = *filled
                                .iter()
                                .min_by_key(|&&f| (f as isize - b as isize).abs())
                                .unwrap();
                            t[row + b] = t[row + near];
                        }
                    }
                }
                for slope in 0..2 {
                    let row = slope * ALIGN_BUCKETS;
                    let other = (1 - slope) * ALIGN_BUCKETS;
                    if t[row] == EMPTY {
                        for b in 0..ALIGN_BUCKETS {
                            t[row + b] = t[other + b];
                        }
                    }
                }
                if t.iter().all(|&v| v != EMPTY) {
                    align = Some(t);
                }
            }
        }
    }

    let outcome = if parts.lock { mem.lock() } else { LockOutcome::NotRequested };
    loop_range = loop_range.filter(|_| true);
    let src = SampleSource {
        mem,
        channels: ch,
        storage: parts.storage,
        attack: attack_seg,
        loop_range: loop_range.map(|(a, b)| (a as f64, b as f64)),
        release: release_seg,
        release_rate_mul: parts.release_rate_mul as f64,
        release_xfade_ms: if parts.release_xfade_ms <= 0.0 {
            RELEASE_XFADE_DEFAULT_MS
        } else {
            parts.release_xfade_ms.clamp(RELEASE_XFADE_MIN_MS, RELEASE_XFADE_MAX_MS)
        },
        align,
        attack_peak,
    };
    Ok((src, outcome))
}

impl SampleSource {
    /// Plays the release from frame 0 (the alignment table is not used).
    #[doc(hidden)]
    pub fn with_alignment_disabled(mut self) -> SampleSource {
        self.align = None;
        self
    }

    #[inline(always)]
    fn rd(&self, frame: usize, c: usize) -> f32 {
        let s = frame * self.channels + c;
        let buf = self.mem.as_slice();
        match self.storage {
            Storage::I16 => {
                let o = s * 2;
                debug_assert!(o + 2 <= buf.len());
                // SAFETY: frame indices stay inside the guarded layout (see `at`).
                let v = unsafe { (buf.as_ptr().add(o) as *const i16).read_unaligned() };
                i16::from_le(v) as f32 * (1.0 / 32768.0)
            }
            Storage::I24 => {
                let o = s * 3;
                debug_assert!(o + 4 <= buf.len());
                // SAFETY: as above; the 8 pad bytes keep this 4-byte load inside the buffer.
                let w = u32::from_le(unsafe { (buf.as_ptr().add(o) as *const u32).read_unaligned() });
                ((w << 8) as i32 >> 8) as f32 * (1.0 / 8388608.0)
            }
        }
    }

    /// Interpolated frame of `seg` at fractional position `p` (>= 0).
    #[inline(always)]
    fn at(&self, seg: Segment, p: f64) -> (f32, f32) {
        let i = p as usize;
        let t = (p - i as f64) as f32;
        let f = seg.base as usize + i;
        let one = |c: usize| -> f32 {
            let x0 = self.rd(f, c);
            let x1 = self.rd(f + 1, c);
            match INTERPOLATION {
                Interp::Linear => x0 + (x1 - x0) * t,
                Interp::Cubic => {
                    let xm1 = self.rd(f - 1, c);
                    let x2 = self.rd(f + 2, c);
                    let c1 = 0.5 * (x1 - xm1);
                    let c2 = xm1 - 2.5 * x0 + 2.0 * x1 - 0.5 * x2;
                    let c3 = 0.5 * (x2 - xm1) + 1.5 * (x0 - x1);
                    ((c3 * t + c2) * t + c1) * t + x0
                }
            }
        };
        if self.channels == 1 {
            let v = one(0);
            (v, v)
        } else {
            (one(0), one(1))
        }
    }

    #[inline(always)]
    fn wrap(&self, pos: f64) -> f64 {
        match self.loop_range {
            Some((ls, le)) if pos >= le => ls + (pos - ls) % (le - ls),
            _ => pos,
        }
    }
}

impl Source for SampleSource {
    fn start(&self, v: &mut VoiceState, p: &StartParams, _random: f64) {
        v.pos = 0.0;
        v.pos2 = 0.0;
        v.rate = p.rate;
        v.aux_i = [SUSTAIN, 0, 0, 0];
        v.released = false;
    }

    fn render(&self, v: &mut VoiceState, ctx: &BlockCtx, l: &mut [f32], r: &mut [f32]) -> usize {
        let na = self.attack.len as f64;
        let nr = self.release.map_or(0.0, |s| s.len as f64);
        for j in 0..ctx.frames {
            let mut step = v.rate * ctx.pitch.map_or(1.0, |p| p[j] as f64);
            if !step.is_finite() || step < 0.0 {
                step = 0.0;
            }
            match v.aux_i[0] {
                SUSTAIN => {
                    if v.pos >= na {
                        return j;
                    }
                    let (a, b) = self.at(self.attack, v.pos);
                    l[j] = a;
                    r[j] = b;
                    v.pos = self.wrap(v.pos + step);
                    if self.loop_range.is_none() && v.pos >= na {
                        return j + 1;
                    }
                }
                XFADE => {
                    let Some(rel) = self.release else { return j };
                    if v.aux_i[2] == 0 {
                        v.aux_i[2] = ((self.release_xfade_ms * ctx.sample_rate / 1000.0).round() as u32).max(1);
                    }
                    if v.pos2 >= nr {
                        return j;
                    }
                    let g = (v.aux_i[1] + 1) as f32 / v.aux_i[2] as f32;
                    let (al, ar) = if v.pos < na { self.at(self.attack, v.pos) } else { (0.0, 0.0) };
                    let (rl, rr) = self.at(rel, v.pos2);
                    l[j] = (1.0 - g) * al + g * rl;
                    r[j] = (1.0 - g) * ar + g * rr;
                    v.pos = self.wrap(v.pos + step);
                    v.pos2 += step * self.release_rate_mul;
                    v.aux_i[1] += 1;
                    if v.aux_i[1] >= v.aux_i[2] {
                        v.aux_i[0] = RELEASE;
                    }
                    if v.pos2 >= nr {
                        return j + 1;
                    }
                }
                _ => {
                    let Some(rel) = self.release else { return j };
                    if v.pos2 >= nr {
                        return j;
                    }
                    let (a, b) = self.at(rel, v.pos2);
                    l[j] = a;
                    r[j] = b;
                    v.pos2 += step * self.release_rate_mul;
                    if v.pos2 >= nr {
                        return j + 1;
                    }
                }
            }
        }
        ctx.frames
    }

    fn release_mode(&self) -> ReleaseMode {
        if self.release.is_some() {
            ReleaseMode::Source
        } else {
            ReleaseMode::Ramp { ms: NO_RELEASE_FADE_MS }
        }
    }

    fn release(&self, v: &mut VoiceState) {
        if v.aux_i[0] != SUSTAIN || self.release.is_none() {
            return;
        }
        let pos = v.pos.min(self.attack.len as f64 - 1.0).max(0.0);
        let (l0, r0) = self.at(self.attack, pos);
        let y0 = 0.5 * (l0 + r0);
        let (l1, r1) = self.at(self.attack, self.wrap(pos + 1.0).min(self.attack.len as f64 - 1.0));
        let y1 = 0.5 * (l1 + r1);
        let slope = (y1 >= y0) as usize;
        v.pos2 = match &self.align {
            Some(t) => t[slope * ALIGN_BUCKETS + bucket(y0, self.attack_peak)] as f64,
            None => 0.0,
        };
        v.aux_i = [XFADE, 0, 0, 0];
        v.released = true;
    }

    fn attack_ms(&self) -> f32 {
        SAMPLE_ATTACK_MS
    }

    fn bytes(&self) -> usize {
        self.mem.len()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sine(n: usize, hz: f32) -> Vec<f32> {
        (0..n).map(|i| 0.5 * (std::f32::consts::TAU * hz * i as f32 / 48000.0).sin()).collect()
    }

    fn parts<'a>(attack: &'a [f32], release: Option<&'a [f32]>, storage: Storage) -> SampleParts<'a> {
        SampleParts {
            channels: 1,
            attack,
            loop_range: Some((0, attack.len())),
            loop_xfade: 0,
            release,
            release_rate_mul: 1.0,
            release_xfade_ms: 10.0,
            period: None,
            storage,
            lock: false,
        }
    }

    fn ctx(frames: usize, pitch: Option<&[f32]>) -> BlockCtx<'_> {
        BlockCtx { sample_rate: 48000.0, frames, pitch, params: &*Box::leak(Box::new(crate::params::ParamTable::new())) }
    }

    #[test]
    fn pitch_buffer_scales_both_heads() {
        let a = sine(4800, 440.0);
        let r = sine(4800, 440.0);
        let (src, _) = build_sample(&parts(&a, Some(&r), Storage::I16)).unwrap();
        let mut v = VoiceState::default();
        src.start(&mut v, &StartParams { rate: 0.5, gain: 1.0, pan: 0.0 }, 0.0);
        let pitch = [2.0f32; 64];
        let (mut l, mut rr) = ([0.0f32; 64], [0.0f32; 64]);
        src.render(&mut v, &ctx(64, Some(&pitch)), &mut l, &mut rr);
        assert!((v.pos - 64.0).abs() < 1e-9);
        src.release(&mut v);
        let p0 = v.pos2;
        let mut v2 = v;
        src.render(&mut v2, &ctx(64, Some(&pitch)), &mut l, &mut rr);
        assert!((v2.pos2 - p0 - 64.0).abs() < 1e-9, "{} {}", v2.pos2, p0);
    }

    #[test]
    fn unpitched_layer_starts_the_release_at_zero() {
        let a = sine(4800, 440.0);
        let r = sine(4800, 440.0);
        let (src, _) = build_sample(&parts(&a, Some(&r), Storage::I24)).unwrap();
        let mut v = VoiceState::default();
        src.start(&mut v, &StartParams { rate: 1.0, gain: 1.0, pan: 0.0 }, 0.0);
        let (mut l, mut rr) = ([0.0f32; 100], [0.0f32; 100]);
        src.render(&mut v, &ctx(100, None), &mut l, &mut rr);
        src.release(&mut v);
        assert_eq!(v.pos2, 0.0);
    }
}
