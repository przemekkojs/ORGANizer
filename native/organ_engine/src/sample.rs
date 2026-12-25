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

/// The release of a key held at most `max_hold_ms`.
#[derive(Clone, Copy)]
pub struct ShortPart<'a> {
    pub max_hold_ms: f32,
    pub data: &'a [f32],
    pub rate_mul: f32,
    pub xfade_ms: f32,
}

pub struct SampleParts<'a> {
    pub channels: usize,
    pub attack: &'a [f32],
    pub loop_range: Option<(usize, usize)>,
    pub loop_xfade: usize,
    /// (start, end, crossfade) of every loop; used instead of `loop_range`
    /// when there are two or more.
    pub loops: &'a [(usize, usize, usize)],
    /// The release of the longest hold.
    pub release: Option<&'a [f32]>,
    /// Releases of shorter holds, ascending; used only beside `release`.
    pub short: &'a [ShortPart<'a>],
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

/// One of several loops: its last frames, crossfaded towards the frames before
/// its start, live in a segment of their own, so loops may overlap.
#[derive(Clone, Copy)]
struct Loop {
    start: f64,
    end: f64,
    /// From here on the tail is read instead of the attack.
    fade_from: f64,
    tail: Segment,
}

/// One recorded release and how it is entered.
struct Release {
    seg: Segment,
    rate_mul: f64,
    xfade_ms: f32,
    align: Option<[u32; 2 * ALIGN_BUCKETS]>,
}

pub struct SampleSource {
    mem: SampleMemory,
    channels: usize,
    storage: Storage,
    attack: Segment,
    loop_range: Option<(f64, f64)>,
    /// Empty unless there are two or more.
    loops: Vec<Loop>,
    release: Option<Release>,
    /// (longest hold in ms, release), ascending.
    short: Vec<(f32, Release)>,
    attack_peak: f32,
}

/// xorshift32 on the bits kept in `aux[2]`.
#[inline(always)]
fn next_random(v: &mut VoiceState) -> u32 {
    let mut x = v.aux[2].to_bits();
    x ^= x << 13;
    x ^= x >> 17;
    x ^= x << 5;
    v.aux[2] = f32::from_bits(x);
    x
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

fn mono(data: &[f32], ch: usize, i: usize) -> f32 {
    if ch == 1 {
        data[i]
    } else {
        0.5 * (data[2 * i] + data[2 * i + 1])
    }
}

/// Where in a release to enter it, by the slope and level at key up.
fn align_table(r: &[f32], ch: usize, p: f32) -> Option<[u32; 2 * ALIGN_BUCKETS]> {
    let nr = r.len() / ch;
    if !p.is_finite() || p <= 0.0 || (nr as f32) < 2.0 * p {
        return None;
    }
    let region = ((2.0 * p).ceil() as usize).min(nr / 2).min(ALIGN_MAX_FRAMES);
    let peak_r = (0..region).fold(0.0f32, |m, i| m.max(mono(r, ch, i).abs()));
    if peak_r <= 0.0 || region < 2 {
        return None;
    }
    const EMPTY: u32 = u32::MAX;
    let mut t = [EMPTY; 2 * ALIGN_BUCKETS];
    for i in 0..region - 1 {
        let y0 = mono(r, ch, i);
        let y1 = mono(r, ch, i + 1);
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
    t.iter().all(|&v| v != EMPTY).then_some(t)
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
    let several: &[(usize, usize, usize)] = if parts.loops.len() > 1 { parts.loops } else { &[] };
    if several.iter().any(|&(ls, le, _)| le <= ls || le > na) {
        return Err(SampleError::Format("bad loop range".into()));
    }
    // With several, the longest one stands for the loop where one is wanted.
    let loop_range = several
        .iter()
        .map(|&(ls, le, _)| (ls, le))
        .max_by_key(|&(ls, le)| le - ls)
        .or(parts.loop_range);
    if let Some((ls, le)) = loop_range {
        if le <= ls || le > na {
            return Err(SampleError::Format("bad loop range".into()));
        }
    }
    // Loop crossfade bake (several loops keep the attack as recorded).
    if let Some((ls, le)) = loop_range.filter(|_| several.is_empty()) {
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
    // Without a long release there is nothing for a long hold to fall back to.
    let short: Vec<&ShortPart> = match release_data {
        Some(_) => parts.short.iter().filter(|s| !s.data.is_empty()).collect(),
        None => Vec::new(),
    };
    // The long release first, then the short ones.
    let releases: Vec<&[f32]> = release_data.into_iter().chain(short.iter().map(|s| s.data)).collect();
    if releases.iter().any(|r| r.len() % ch != 0) {
        return Err(SampleError::Format("ragged release".into()));
    }

    let frame_bytes = ch * match parts.storage {
        Storage::I16 => 2,
        Storage::I24 => 3,
    };
    let release_frames: usize = releases.iter().map(|r| 1 + r.len() / ch + 3).sum();
    // (start, end, crossfade, frames) per tail; at least two frames, so the
    // interpolation never reads past the loop's end.
    let tails: Vec<(usize, usize, usize, usize)> = several
        .iter()
        .map(|&(ls, le, xfade)| {
            let n = xfade.min(ls).min((le - ls) / 2);
            (ls, le, n, n.max(2).min(le - ls))
        })
        .collect();
    let tail_frames: usize = tails.iter().map(|t| 1 + t.3 + 3).sum();
    let total_frames = 1 + na + 3 + release_frames.max(4) + tail_frames;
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
        let mut rbase = 1 + na + 3 + 1;
        for r in &releases {
            let nr = r.len() / ch;
            w.put_frame(rbase - 1, &frame(r, 0));
            for i in 0..nr {
                w.put_frame(rbase + i, &frame(r, i));
            }
            rbase += nr + 3 + 1;
        }
        let mut tbase = 1 + na + 3 + release_frames.max(4);
        for &(ls, le, n, len) in &tails {
            let first = le - len;
            w.put_frame(tbase, &frame(&attack, first.saturating_sub(1)));
            tbase += 1;
            for i in 0..len {
                let mut f = frame(&attack, first + i);
                // The last `n` frames fade into the `n` before the start.
                if i + n >= len {
                    let j = i + n - len;
                    let g = (j + 1) as f32 / n as f32;
                    let other = frame(&attack, ls - n + j);
                    for c in 0..ch {
                        f[c] = (1.0 - g) * f[c] + g * other[c];
                    }
                }
                w.put_frame(tbase + i, &f);
            }
            for k in 0..3 {
                w.put_frame(tbase + len + k, &frame(&attack, (ls + k).min(le - 1)));
            }
            tbase += len + 3;
        }
    }
    let mut tbase = 1 + na + 3 + release_frames.max(4);
    let loops: Vec<Loop> = tails
        .iter()
        .map(|&(ls, le, _, len)| {
            let tail = Segment { base: (tbase + 1) as u32, len: len as u32 };
            tbase += 1 + len + 3;
            Loop { start: ls as f64, end: le as f64, fade_from: (le - len) as f64, tail }
        })
        .collect();
    let attack_seg = Segment { base: 1, len: na as u32 };
    // Peak of the loop region (else the whole attack).
    let (p0, p1) = loop_range.unwrap_or((0, na));
    let mut attack_peak = (p0..p1).fold(0.0f32, |m, i| m.max(mono(&attack, ch, i).abs()));
    if attack_peak <= 0.0 {
        attack_peak = 1.0;
    }

    let mut base = 1 + na + 3 + 1;
    let mut built = releases.iter().enumerate().map(|(k, data)| {
        let (rate_mul, xfade_ms) = match k {
            0 => (parts.release_rate_mul, parts.release_xfade_ms),
            _ => (short[k - 1].rate_mul, short[k - 1].xfade_ms),
        };
        let nr = data.len() / ch;
        let seg = Segment { base: base as u32, len: nr as u32 };
        base += nr + 3 + 1;
        Release {
            seg,
            rate_mul: rate_mul as f64,
            xfade_ms: if xfade_ms <= 0.0 {
                RELEASE_XFADE_DEFAULT_MS
            } else {
                xfade_ms.clamp(RELEASE_XFADE_MIN_MS, RELEASE_XFADE_MAX_MS)
            },
            align: parts.period.and_then(|p| align_table(data, ch, p)),
        }
    });
    let release = built.next();
    let short: Vec<(f32, Release)> = short.iter().map(|s| s.max_hold_ms).zip(built).collect();

    let outcome = if parts.lock { mem.lock() } else { LockOutcome::NotRequested };
    let src = SampleSource {
        mem,
        channels: ch,
        storage: parts.storage,
        attack: attack_seg,
        loop_range: loop_range.map(|(a, b)| (a as f64, b as f64)),
        loops,
        release,
        short,
        attack_peak,
    };
    Ok((src, outcome))
}

impl SampleSource {
    /// Plays the release from frame 0 (the alignment table is not used).
    #[doc(hidden)]
    pub fn with_alignment_disabled(mut self) -> SampleSource {
        for r in self.release.iter_mut().chain(self.short.iter_mut().map(|(_, r)| r)) {
            r.align = None;
        }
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

    /// The attack frame under the playhead (`aux[1]`: the loop being played).
    #[inline(always)]
    fn head(&self, v: &VoiceState, pos: f64) -> (f32, f32) {
        match self.loops.get(v.aux[1] as usize) {
            Some(l) if pos >= l.fade_from && pos < l.end => self.at(l.tail, pos - l.fade_from),
            _ => self.at(self.attack, pos),
        }
    }

    /// The playhead after moving to `pos`. At a loop's end it jumps to that
    /// loop's start and picks at random (`aux[2]`: the voice's own state) a
    /// loop whose tail is still ahead to play to next.
    #[inline(always)]
    fn advance(&self, v: &mut VoiceState, pos: f64) -> f64 {
        if self.loops.is_empty() {
            return self.wrap(pos);
        }
        let Some(l) = self.loops.get(v.aux[1] as usize) else { return pos };
        if pos < l.end {
            return pos;
        }
        let new = l.start + (pos - l.start) % (l.end - l.start);
        let ahead = |x: &&Loop| x.fade_from >= new;
        let count = self.loops.iter().filter(ahead).count();
        if count > 0 {
            let pick = next_random(v) as usize % count;
            if let Some((i, _)) = self.loops.iter().enumerate().filter(|(_, x)| ahead(x)).nth(pick) {
                v.aux[1] = i as f32;
            }
        }
        new
    }

    /// The release picked at key up (`aux_i[3]`: 0 = the long one).
    #[inline(always)]
    fn chosen(&self, v: &VoiceState) -> Option<&Release> {
        match v.aux_i[3] as usize {
            0 => self.release.as_ref(),
            k => self.short.get(k - 1).map(|(_, r)| r),
        }
    }

    /// Frames after which a releasing voice must be silent, or 0 when its limit
    /// is off or the recorded release ends within it anyway (then nothing may
    /// change). Tremolo is left out of the estimate.
    fn limit_frames(&self, v: &VoiceState, sample_rate: f32) -> u32 {
        let Some(rel) = self.chosen(v) else { return 0 };
        if v.release_limit_ms <= 0.0 {
            return 0;
        }
        let limit = (v.release_limit_ms * sample_rate / 1000.0).round().max(1.0);
        // At a zero or invalid rate the release never ends, so the limit holds.
        let end = v.pos2 + limit as f64 * v.rate * rel.rate_mul;
        if end >= rel.seg.len as f64 {
            0
        } else {
            limit as u32
        }
    }

    /// The dry playback, before the release limit.
    fn play(&self, v: &mut VoiceState, ctx: &BlockCtx, l: &mut [f32], r: &mut [f32]) -> usize {
        let na = self.attack.len as f64;
        let rel = self.chosen(v);
        let nr = rel.map_or(0.0, |r| r.seg.len as f64);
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
                    let (a, b) = self.head(v, v.pos);
                    l[j] = a;
                    r[j] = b;
                    v.pos = self.advance(v, v.pos + step);
                    if self.loop_range.is_none() && v.pos >= na {
                        return j + 1;
                    }
                }
                XFADE => {
                    let Some(rel) = rel else { return j };
                    if v.aux_i[2] == 0 {
                        v.aux_i[2] = ((rel.xfade_ms * ctx.sample_rate / 1000.0).round() as u32).max(1);
                    }
                    if v.pos2 >= nr {
                        return j;
                    }
                    let g = (v.aux_i[1] + 1) as f32 / v.aux_i[2] as f32;
                    let (al, ar) = if v.pos < na { self.head(v, v.pos) } else { (0.0, 0.0) };
                    let (rl, rr) = self.at(rel.seg, v.pos2);
                    l[j] = (1.0 - g) * al + g * rl;
                    r[j] = (1.0 - g) * ar + g * rr;
                    v.pos = self.advance(v, v.pos + step);
                    v.pos2 += step * rel.rate_mul;
                    v.aux_i[1] += 1;
                    if v.aux_i[1] >= v.aux_i[2] {
                        v.aux_i[0] = RELEASE;
                    }
                    if v.pos2 >= nr {
                        return j + 1;
                    }
                }
                _ => {
                    let Some(rel) = rel else { return j };
                    if v.pos2 >= nr {
                        return j;
                    }
                    let (a, b) = self.at(rel.seg, v.pos2);
                    l[j] = a;
                    r[j] = b;
                    v.pos2 += step * rel.rate_mul;
                    if v.pos2 >= nr {
                        return j + 1;
                    }
                }
            }
        }
        ctx.frames
    }
}

impl Source for SampleSource {
    fn start(&self, v: &mut VoiceState, p: &StartParams, random: f64) {
        v.pos = 0.0;
        v.pos2 = 0.0;
        v.rate = p.rate;
        v.release_limit_ms = p.release_limit_ms;
        v.limit_frames = 0;
        v.released_frames = 0;
        v.aux[0] = 0.0; // milliseconds held
        v.aux[1] = 0.0;
        if !self.loops.is_empty() {
            let seed = (random * u32::MAX as f64) as u32 | 1;
            v.aux[2] = f32::from_bits(seed);
            v.aux[1] = (next_random(v) as usize % self.loops.len()) as f32;
        }
        v.aux_i = [SUSTAIN, 0, 0, 0];
        v.released = false;
    }

    fn render(&self, v: &mut VoiceState, ctx: &BlockCtx, l: &mut [f32], r: &mut [f32]) -> usize {
        if !v.released {
            let n = self.play(v, ctx, l, r);
            v.aux[0] += n as f32 * 1000.0 / ctx.sample_rate;
            return n;
        }
        if v.released_frames == 0 {
            v.limit_frames = self.limit_frames(v, ctx.sample_rate);
        }
        let limit = v.limit_frames;
        if limit == 0 {
            let n = self.play(v, ctx, l, r);
            v.released_frames = v.released_frames.saturating_add(n as u32);
            return n;
        }
        // The voice ends at the limit (a short render); its last half fades.
        let left = limit.saturating_sub(v.released_frames);
        let frames = ctx.frames.min(left as usize);
        let n = self.play(v, &BlockCtx { frames, ..*ctx }, l, r);
        let half = 0.5 * limit as f32;
        for (j, (x, y)) in l[..n].iter_mut().zip(&mut r[..n]).enumerate() {
            let g = ((left - j as u32) as f32 / half).min(1.0);
            *x *= g;
            *y *= g;
        }
        v.released_frames += n as u32;
        n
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
        let (l0, r0) = self.head(v, pos);
        let y0 = 0.5 * (l0 + r0);
        let mut next = *v; // a look ahead must not spend the voice's random state
        let after = self.advance(&mut next, pos + 1.0).min(self.attack.len as f64 - 1.0);
        let (l1, r1) = self.head(&next, after);
        let y1 = 0.5 * (l1 + r1);
        let slope = (y1 >= y0) as usize;
        // The first short release that covers the hold, else the long one.
        let held = v.aux[0];
        let index = self.short.iter().position(|&(max, _)| held <= max).map_or(0, |i| i + 1);
        v.aux_i[3] = index as u32;
        let align = self.chosen(v).and_then(|r| r.align);
        v.pos2 = match &align {
            Some(t) => t[slope * ALIGN_BUCKETS + bucket(y0, self.attack_peak)] as f64,
            None => 0.0,
        };
        v.aux_i = [XFADE, 0, 0, index as u32];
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
            loops: &[],
            release,
            short: &[],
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
        src.start(&mut v, &StartParams { rate: 0.5, gain: 1.0, pan: 0.0, release_limit_ms: 0.0 }, 0.0);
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
        src.start(&mut v, &StartParams { rate: 1.0, gain: 1.0, pan: 0.0, release_limit_ms: 0.0 }, 0.0);
        let (mut l, mut rr) = ([0.0f32; 100], [0.0f32; 100]);
        src.render(&mut v, &ctx(100, None), &mut l, &mut rr);
        src.release(&mut v);
        assert_eq!(v.pos2, 0.0);
    }

    /// Plays 1000 frames, releases with `limit_ms` and renders until the end.
    fn released(src: &SampleSource, rate: f64, limit_ms: f32, block: usize) -> Vec<f32> {
        let mut v = VoiceState::default();
        src.start(&mut v, &StartParams { rate, gain: 1.0, pan: 0.0, release_limit_ms: limit_ms }, 0.0);
        let (mut l, mut r) = (vec![0.0f32; 1000], vec![0.0f32; 1000]);
        src.render(&mut v, &ctx(1000, None), &mut l, &mut r);
        src.release(&mut v);
        let mut out = Vec::new();
        for _ in 0..100_000 {
            let n = src.render(&mut v, &ctx(block, None), &mut l, &mut r);
            assert_eq!(l[..n], r[..n]);
            out.extend_from_slice(&l[..n]);
            if n < block {
                return out;
            }
        }
        panic!("the voice never ended");
    }

    #[test]
    fn limit_ends_the_voice_at_the_limit() {
        // Constant 0.5, so the output is the fade itself; 1 s of release.
        let a = vec![0.5f32; 4800];
        let rel = vec![0.5f32; 48000];
        let (src, _) = build_sample(&parts(&a, Some(&rel), Storage::I24)).unwrap();
        // The rate does not change the time; 100 ends on a block edge, 256 inside one.
        for rate in [1.0, 0.5, 1.7] {
            for block in [100, 256] {
                let out = released(&src, rate, 100.0, block);
                assert_eq!(out.len(), 4800, "rate {rate}, block {block}");
                for (i, &x) in out.iter().enumerate() {
                    let want = 0.5 * ((4800 - i) as f32 / 2400.0).min(1.0);
                    assert!((x - want).abs() < 1e-5, "rate {rate}, frame {i}: {x} vs {want}");
                }
            }
        }
    }

    #[test]
    fn limit_shorter_than_the_crossfade_still_holds() {
        let a = vec![0.5f32; 4800];
        let rel = vec![0.5f32; 48000];
        let mut p = parts(&a, Some(&rel), Storage::I24);
        p.release_xfade_ms = 200.0;
        let (src, _) = build_sample(&p).unwrap();
        let out = released(&src, 1.0, 50.0, 256);
        assert_eq!(out.len(), 2400);
        assert!(out[2399].abs() < 1e-3);
    }

    #[test]
    fn limit_longer_than_release_is_identical() {
        let a = sine(4800, 440.0);
        let rel = sine(4800, 440.0); // 100 ms at rate 1, 200 ms at rate 0.5
        let (src, _) = build_sample(&parts(&a, Some(&rel), Storage::I24)).unwrap();
        for (rate, limit) in [(1.0, 100.0), (1.0, 110.0), (1.0, 3000.0), (0.5, 210.0)] {
            let full = released(&src, rate, 0.0, 256);
            assert_eq!(released(&src, rate, limit, 256), full, "rate {rate}, limit {limit}");
        }
        // The same limit does cut the slower (longer) release.
        assert_eq!(released(&src, 0.5, 110.0, 256).len(), 5280);
    }

    #[test]
    fn zero_is_identical() {
        // 0 is the release itself: once the crossfade is over, the recorded frames.
        let a = sine(4800, 440.0);
        let rel = sine(9600, 440.0);
        let (src, _) = build_sample(&parts(&a, Some(&rel), Storage::I24)).unwrap();
        let out = released(&src, 1.0, 0.0, 256);
        assert_eq!(out.len(), rel.len());
        for i in 480..rel.len() {
            assert!((out[i] - rel[i]).abs() < 1e-6, "{i}");
        }
        assert_eq!(released(&src, 1.0, -5.0, 256), out);
    }
}
