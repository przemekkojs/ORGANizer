//! Stereo convolution reverb: uniformly partitioned FFT convolution
//! (partition = `BLOCK`), overlap-save.
//!
//! A `Convolver` is built (allocated, FFT'd) off the audio thread and handed
//! over inside a command; nothing in `process` allocates. The wet signal is
//! delayed by one partition (`BLOCK` frames, ~21 ms at 48 kHz), which reads as
//! a pre-delay; the dry signal is untouched. `Reverb` holds the current
//! convolver and, while a swap fades, the previous one; a convolver that is
//! no longer needed comes back out of `swap`/`take_finished` so the caller can
//! free it on the control side.

use std::sync::Arc;

use realfft::num_complex::Complex;
use realfft::{ComplexToReal, RealFftPlanner, RealToComplex};

use crate::BLOCK;

/// FFT length of one partition step.
const FFT_LEN: usize = 2 * BLOCK;
const BINS: usize = BLOCK + 1;
/// Longest impulse kept, per channel (10 s at 96 kHz); longer is truncated.
pub const MAX_IMPULSE_FRAMES: usize = 960_000;
/// Cross-fade when the impulse changes.
pub const FADE_MS: f32 = 50.0;

struct Chan {
    /// Partition spectra of the impulse, `parts * BINS`.
    h: Vec<Complex<f32>>,
    /// Spectra of the last `parts` input blocks (ring, newest at `head`).
    fdl: Vec<Complex<f32>>,
    head: usize,
    /// Last two input blocks (older first); the newest fills while `pos` runs.
    win: Vec<f32>,
    /// Result of the previous step, read out while the next block fills.
    out: Vec<f32>,
    pos: usize,
}

pub struct Convolver {
    chans: [Chan; 2],
    parts: usize,
    fwd: Arc<dyn RealToComplex<f32>>,
    inv: Arc<dyn ComplexToReal<f32>>,
    scratch_f: Vec<Complex<f32>>,
    scratch_i: Vec<Complex<f32>>,
    time: Vec<f32>,
    spec: Vec<Complex<f32>>,
    acc: Vec<Complex<f32>>,
}

impl Convolver {
    /// Allocates everything. Non-finite impulse values count as 0; an empty
    /// or all-empty impulse gives `None`. Longer than `MAX_IMPULSE_FRAMES` is
    /// truncated with a short fade.
    pub fn new(left: &[f32], right: &[f32]) -> Option<Convolver> {
        let len = left.len().max(right.len()).min(MAX_IMPULSE_FRAMES);
        if len == 0 {
            return None;
        }
        let parts = len.div_ceil(BLOCK);
        let mut planner = RealFftPlanner::<f32>::new();
        let fwd = planner.plan_fft_forward(FFT_LEN);
        let inv = planner.plan_fft_inverse(FFT_LEN);
        let mut scratch_f = fwd.make_scratch_vec();
        let scratch_i = inv.make_scratch_vec();
        let mut time = vec![0.0f32; FFT_LEN];
        let mut spec = vec![Complex::new(0.0, 0.0); BINS];
        let truncated = left.len().max(right.len()) > MAX_IMPULSE_FRAMES;
        let fade = (len / 100).max(1);
        let mut build = |src: &[f32]| -> Chan {
            let mut h = vec![Complex::new(0.0, 0.0); parts * BINS];
            for p in 0..parts {
                time.fill(0.0);
                for i in 0..BLOCK {
                    let at = p * BLOCK + i;
                    if at >= len {
                        break;
                    }
                    let mut v = src.get(at).copied().unwrap_or(0.0);
                    if !v.is_finite() {
                        v = 0.0;
                    }
                    if truncated && at >= len - fade {
                        v *= (len - at) as f32 / fade as f32;
                    }
                    time[i] = v;
                }
                fwd.process_with_scratch(&mut time, &mut spec, &mut scratch_f)
                    .expect("fft sizes are fixed");
                h[p * BINS..(p + 1) * BINS].copy_from_slice(&spec);
            }
            Chan {
                h,
                fdl: vec![Complex::new(0.0, 0.0); parts * BINS],
                head: 0,
                win: vec![0.0; FFT_LEN],
                out: vec![0.0; BLOCK],
                pos: 0,
            }
        };
        let l = build(left);
        let r = build(right);
        Some(Convolver {
            chans: [l, r],
            parts,
            fwd,
            inv,
            scratch_f,
            scratch_i,
            time,
            spec,
            acc: vec![Complex::new(0.0, 0.0); BINS],
        })
    }

    /// Convolve `input` into `output` (same length), channel `c`.
    fn run(&mut self, c: usize, input: &[f32], output: &mut [f32]) {
        let parts = self.parts;
        for (x, y) in input.iter().zip(output.iter_mut()) {
            let ch = &mut self.chans[c];
            ch.win[BLOCK + ch.pos] = *x;
            *y = ch.out[ch.pos];
            ch.pos += 1;
            if ch.pos == BLOCK {
                ch.pos = 0;
                self.time.copy_from_slice(&ch.win);
                self.fwd
                    .process_with_scratch(&mut self.time, &mut self.spec, &mut self.scratch_f)
                    .expect("fft sizes are fixed");
                ch.head = (ch.head + parts - 1) % parts;
                ch.fdl[ch.head * BINS..(ch.head + 1) * BINS].copy_from_slice(&self.spec);
                self.acc.fill(Complex::new(0.0, 0.0));
                for k in 0..parts {
                    let f = &ch.fdl[((ch.head + k) % parts) * BINS..][..BINS];
                    let h = &ch.h[k * BINS..][..BINS];
                    for ((a, f), h) in self.acc.iter_mut().zip(f).zip(h) {
                        a.re += f.re * h.re - f.im * h.im;
                        a.im += f.re * h.im + f.im * h.re;
                    }
                }
                self.acc[0].im = 0.0;
                self.acc[BINS - 1].im = 0.0;
                self.inv
                    .process_with_scratch(&mut self.acc, &mut self.time, &mut self.scratch_i)
                    .expect("fft sizes are fixed");
                let scale = 1.0 / FFT_LEN as f32;
                for (o, t) in ch.out.iter_mut().zip(&self.time[BLOCK..]) {
                    *o = t * scale;
                }
                ch.win.copy_within(BLOCK.., 0);
            }
        }
    }
}

/// The current convolver plus the one fading out.
pub struct Reverb {
    cur: Option<Box<Convolver>>,
    old: Option<Box<Convolver>>,
    fade_pos: usize,
    fade_len: usize,
    tmp_l: Box<[f32]>,
    tmp_r: Box<[f32]>,
}

impl Reverb {
    pub fn new(sample_rate: f32) -> Reverb {
        Reverb {
            cur: None,
            old: None,
            fade_pos: 0,
            fade_len: fade_frames(sample_rate),
            tmp_l: vec![0.0; BLOCK].into_boxed_slice(),
            tmp_r: vec![0.0; BLOCK].into_boxed_slice(),
        }
    }

    pub fn set_sample_rate(&mut self, sample_rate: f32) {
        self.fade_len = fade_frames(sample_rate);
    }

    /// True while there is anything to run (a convolver or a fading one).
    pub fn is_active(&self) -> bool {
        self.cur.is_some() || self.old.is_some()
    }

    /// Install `new` (`None` = off); the current one fades out. Returns the
    /// convolver that fell out entirely (a still-fading older one), to be
    /// freed off the audio thread.
    pub fn swap(&mut self, new: Option<Box<Convolver>>) -> Option<Box<Convolver>> {
        let dropped = self.old.take();
        self.old = self.cur.take();
        self.cur = new;
        self.fade_pos = 0;
        dropped
    }

    /// The faded-out convolver, once its fade is over.
    pub fn take_finished(&mut self) -> Option<Box<Convolver>> {
        if self.fade_pos >= self.fade_len + BLOCK {
            self.old.take()
        } else {
            None
        }
    }

    /// Wet signal of `in_*` into `out_*` (all the same length, at most BLOCK).
    pub fn process(&mut self, in_l: &[f32], in_r: &[f32], out_l: &mut [f32], out_r: &mut [f32]) {
        let n = in_l.len();
        match self.cur.as_mut() {
            Some(c) => {
                c.run(0, in_l, out_l);
                c.run(1, in_r, out_r);
            }
            None => {
                out_l.fill(0.0);
                out_r.fill(0.0);
            }
        }
        if let Some(old) = self.old.as_mut() {
            old.run(0, in_l, &mut self.tmp_l[..n]);
            old.run(1, in_r, &mut self.tmp_r[..n]);
            let len = self.fade_len.max(1) as f32;
            for i in 0..n {
                // The new convolver is silent for its first partition; start
                // the cross-fade only when its output begins.
                let w = ((self.fade_pos + i).saturating_sub(BLOCK) as f32 / len).min(1.0);
                out_l[i] = out_l[i] * w + self.tmp_l[i] * (1.0 - w);
                out_r[i] = out_r[i] * w + self.tmp_r[i] * (1.0 - w);
            }
            self.fade_pos += n;
        }
    }
}

fn fade_frames(sample_rate: f32) -> usize {
    ((FADE_MS * 0.001 * sample_rate.max(1.0)) as usize).max(1)
}
