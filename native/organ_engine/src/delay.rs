//! A stereo delay line whose length changes by cross-fading between two taps,
//! so a change never bends the pitch.

/// Ring length (a power of two): 20 ms up to 384 kHz.
const RING: usize = 8192;
const FADE_MS: f32 = 20.0;
pub const MAX_DELAY_MS: f32 = 20.0;

pub struct Delay {
    l: Box<[f32]>,
    r: Box<[f32]>,
    write: usize,
    ms: f32,
    /// The tap being read, and the one being faded in (equal when not fading).
    current: usize,
    next: usize,
    fade: usize,
}

impl Delay {
    /// Allocates; call off the audio thread.
    pub fn new() -> Delay {
        Delay {
            l: vec![0.0; RING].into_boxed_slice(),
            r: vec![0.0; RING].into_boxed_slice(),
            write: 0,
            ms: 0.0,
            current: 0,
            next: 0,
            fade: 0,
        }
    }

    pub fn set(&mut self, ms: f32) {
        self.ms = ms.clamp(0.0, MAX_DELAY_MS);
    }

    fn frames(&self, sample_rate: f32) -> usize {
        ((self.ms * 0.001 * sample_rate).round() as usize).min(RING - 1)
    }

    /// At another rate the taps jump: the stream reopens anyway.
    pub fn set_sample_rate(&mut self, sample_rate: f32) {
        self.current = self.frames(sample_rate);
        self.next = self.current;
        self.fade = 0;
    }

    pub fn process(&mut self, l: &mut [f32], r: &mut [f32], sample_rate: f32) {
        let target = self.frames(sample_rate);
        let length = ((FADE_MS * 0.001 * sample_rate) as usize).max(1);
        for (a, b) in l.iter_mut().zip(r.iter_mut()) {
            // A change during a fade waits for its end.
            if self.next == self.current && target != self.current {
                self.next = target;
                self.fade = 0;
            }
            self.l[self.write] = *a;
            self.r[self.write] = *b;
            let at = (self.write + RING - self.current) % RING;
            (*a, *b) = (self.l[at], self.r[at]);
            if self.next != self.current {
                self.fade += 1;
                let w = (self.fade as f32 / length as f32).min(1.0);
                let to = (self.write + RING - self.next) % RING;
                *a += w * (self.l[to] - *a);
                *b += w * (self.r[to] - *b);
                if self.fade >= length {
                    self.current = self.next;
                }
            }
            self.write = (self.write + 1) % RING;
        }
    }
}

impl Default for Delay {
    fn default() -> Delay {
        Delay::new()
    }
}
