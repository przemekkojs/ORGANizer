//! The engine: a control side (any non-audio thread, serialised by a mutex)
//! and an audio side (`Renderer`, one thread at a time) that share nothing but
//! two lock-free rings and atomic counters. With enough instances the audio
//! side hands step 4 (rendering the instances) to a fixed worker pool
//! (`pool.rs`) and waits for it; everything else stays on the audio thread.
//!
//! Real-time contract of `render`: no allocation, no deallocation, no blocking
//! lock. Sources reach the audio side as `Arc`s inside commands and leave it
//! through the garbage ring, so their last reference is always dropped on the
//! control side. Starts carry a `SourceId`, so the audio side never touches a
//! reference count.

use std::cell::UnsafeCell;
use std::fmt;
use std::ops::{Deref, DerefMut};
use std::sync::atomic::{AtomicBool, AtomicU16, AtomicU32, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::Instant;

use rtrb::{Consumer, Producer, PushError, RingBuffer};

use crate::bus::{Bus, BusParam, SmoothedGain};
use crate::command::{self, Command, Controller, Garbage, COMMAND_CAPACITY};
use crate::denormal::FtzGuard;
use crate::handles::HandleMap;
use crate::limiter::Limiter;
use crate::pool::{usable_cpus, WorkerPool};
use crate::reverb::{Convolver, Reverb, Width};
use crate::shelf::{Shelf, ShelfKind};
use crate::params::{ParamTable, MAX_PARAM_BLOCKS, PARAM_BLOCK_LEN};
use crate::source::{BlockCtx, ReleaseMode, Source, SourceId, StartParams};
use crate::stats::{SharedStats, StatsSnapshot};
use crate::voices::{Slot, SlotPool, SlotState};
use crate::{
    BLOCK, MAX_BUSES, MAX_POLYPHONY, MAX_RENDER_THREADS, MAX_SOURCES, MAX_VOICES, PARALLEL_MIN_ACTIVE,
    RENDER_CHUNK, STEAL_FADE_MS,
};

/// `into` = the mono of a stereo pair, sample by sample.
fn keep_mono(into: &mut [f32], l: &[f32], r: &[f32]) {
    for (m, (&l, &r)) in into.iter_mut().zip(l.iter().zip(r.iter())) {
        *m = 0.5 * (l + r);
    }
}

/// RBJ slope of the treble shelf; `sound/treble.py` draws the same curve.
const TREBLE_SLOPE: f32 = 0.5;

/// Frames the analysis tap holds (a second at 48 kHz); a full tap drops.
const TAP_CAPACITY: usize = 48_000;

/// One tapped frame: dry mono, reverb mono, output left, output right.
pub type TapFrame = [f32; 4];

#[derive(Clone, Copy, Debug)]
pub struct EngineConfig {
    pub sample_rate: u32,
    pub max_polyphony: u32,
    /// Render threads including the audio thread, capped at the CPUs the
    /// process may use (`pool::usable_cpus`) and `MAX_RENDER_THREADS`;
    /// 0 = one per usable CPU, at most 8. `stats().threads` says what runs.
    pub threads: usize,
    /// Seed of the random start phases.
    pub seed: u64,
}

impl Default for EngineConfig {
    fn default() -> Self {
        EngineConfig {
            sample_rate: 48000,
            max_polyphony: 256,
            threads: 0,
            seed: 0,
        }
    }
}

#[derive(Debug)]
pub enum EngineError {
    /// All `MAX_SOURCES` ids are in use.
    TooManySources,
    /// `MAX_VOICES` voices already hold sources.
    TooManyVoices,
}

impl fmt::Display for EngineError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            EngineError::TooManySources => f.write_str("too many sources"),
            EngineError::TooManyVoices => {
                write!(f, "no more than {MAX_VOICES} voices can sound")
            }
        }
    }
}

impl std::error::Error for EngineError {}

/// Exclusive access to the audio side without a blocking lock: whoever flips
/// `busy` from false to true owns the value until the guard drops.
struct AudioCell<T> {
    busy: AtomicBool,
    value: UnsafeCell<T>,
}

struct AudioGuard<'a, T> {
    cell: &'a AudioCell<T>,
}

impl<T> AudioCell<T> {
    fn new(value: T) -> AudioCell<T> {
        AudioCell {
            busy: AtomicBool::new(false),
            value: UnsafeCell::new(value),
        }
    }

    /// `None` if another thread is inside.
    fn try_enter(&self) -> Option<AudioGuard<'_, T>> {
        if self.busy.swap(true, Ordering::Acquire) {
            None
        } else {
            Some(AudioGuard { cell: self })
        }
    }
}

impl<T> Deref for AudioGuard<'_, T> {
    type Target = T;
    fn deref(&self) -> &T {
        // SAFETY: the guard exists only while `busy` was set by its creator.
        unsafe { &*self.cell.value.get() }
    }
}

impl<T> DerefMut for AudioGuard<'_, T> {
    fn deref_mut(&mut self) -> &mut T {
        // SAFETY: as in `deref`; the guard is the only way to the value.
        unsafe { &mut *self.cell.value.get() }
    }
}

impl<T> Drop for AudioGuard<'_, T> {
    // Also runs while unwinding, so a panic in render does not wedge the engine.
    fn drop(&mut self) {
        self.cell.busy.store(false, Ordering::Release);
    }
}

pub struct Engine {
    max_polyphony: AtomicU32,
    control: Mutex<Controller>,
    tap: Mutex<Consumer<TapFrame>>,
    audio: AudioCell<Renderer>,
    stats: Arc<SharedStats>,
}

// SAFETY: the only non-Sync part is `audio`. Its `Renderer` is reached solely
// through `AudioCell::try_enter`, whose `busy.swap(true)` admits one thread
// at a time (Acquire/Release order its accesses between threads). The control
// side never touches the `Renderer`; it talks to it through the SPSC rings,
// whose producer ends sit behind the control mutex and whose consumer ends
// belong to the `Renderer`. Everything inside is `Send` (sources are
// `Send + Sync`). The `Renderer`'s worker threads reach its data only inside
// `WorkerPool::run`, called by the thread that holds the cell, which waits
// for them before it returns.
unsafe impl Send for Engine {}
unsafe impl Sync for Engine {}

impl Engine {
    /// Starts the render workers (`EngineConfig.threads`); dropping the
    /// engine stops and joins them.
    pub fn new(cfg: EngineConfig) -> Engine {
        let workers = WorkerPool::new(worker_count(cfg.threads, usable_cpus()));
        let stats = Arc::new(SharedStats::new(workers.workers() + 1));
        let (mut controller, commands, garbage) = command::channels();
        let (reverb_garbage, reverb_ring) = command::reverb_ring();
        controller.attach_reverb_garbage(reverb_ring);
        let mut renderer = Renderer::new(&cfg, commands, garbage, Arc::clone(&stats), workers);
        renderer.reverb_garbage = Some(reverb_garbage);
        let (tap_in, tap_out) = RingBuffer::new(TAP_CAPACITY);
        renderer.tap = Some(tap_in);
        let max_polyphony = cfg.max_polyphony.clamp(1, MAX_POLYPHONY);
        Engine {
            max_polyphony: AtomicU32::new(max_polyphony),
            control: Mutex::new(controller),
            tap: Mutex::new(tap_out),
            audio: AudioCell::new(renderer),
            stats,
        }
    }

    fn control(&self) -> MutexGuard<'_, Controller> {
        // A panic under the lock leaves the controller consistent (each
        // operation is a single push or pop), so poisoning is ignored.
        self.control.lock().unwrap_or_else(|e| e.into_inner())
    }

    /// Drop the sources the audio side handed back; publish the backlog.
    fn housekeeping(&self, c: &mut Controller) {
        let drained = c.drain_garbage();
        if drained.sources > 0 {
            self.stats
                .sources
                .fetch_sub(drained.sources, Ordering::Relaxed);
            self.stats
                .source_bytes
                .fetch_sub(drained.bytes, Ordering::Relaxed);
        }
        self.stats.backlog.store(c.backlog_len(), Ordering::Relaxed);
    }

    fn send(&self, cmd: Command) {
        let mut c = self.control();
        c.send(cmd);
        self.housekeeping(&mut c);
    }

    fn reject(&self) {
        self.stats.rejected.fetch_add(1, Ordering::Relaxed);
    }

    /// Register a source; its id stays valid until `remove_source`.
    pub fn add_source(&self, src: Arc<dyn Source>) -> Result<SourceId, EngineError> {
        self.register(None, src)
    }

    /// Register a source that belongs to a voice; at most `MAX_VOICES` voices
    /// hold sources at once.
    pub fn add_voice_source(&self, voice: u32, src: Arc<dyn Source>)
        -> Result<SourceId, EngineError> {
        self.register(Some(voice), src)
    }

    /// Count sources (shared by several voices) for others of them, all at once.
    pub fn set_source_voices(&self, moves: &[(SourceId, u32)]) -> Result<(), EngineError> {
        let moves: Vec<(u32, u32)> = moves.iter().map(|&(id, voice)| (id.0, voice)).collect();
        if self.control().voices.reassign(&moves) {
            Ok(())
        } else {
            Err(EngineError::TooManyVoices)
        }
    }

    fn register(&self, voice: Option<u32>, src: Arc<dyn Source>)
        -> Result<SourceId, EngineError> {
        let bytes = src.bytes() as u64;
        let mut c = self.control();
        self.housekeeping(&mut c);
        if voice.is_some_and(|voice| !c.voices.allows(voice)) {
            return Err(EngineError::TooManyVoices);
        }
        let id = c.alloc_id().ok_or(EngineError::TooManySources)?;
        if let Some(voice) = voice {
            c.voices.add(id.0, voice);
        }
        // Counted before the command is visible, so a quick drain cannot underflow.
        self.stats.sources.fetch_add(1, Ordering::Relaxed);
        self.stats.source_bytes.fetch_add(bytes, Ordering::Relaxed);
        c.send(Command::AddSource(id, src));
        self.stats.backlog.store(c.backlog_len(), Ordering::Relaxed);
        Ok(id)
    }

    /// Fade out every instance of the source; the id is reused once the audio
    /// side has let go of it and a control call (e.g. `flush`) collected it.
    pub fn remove_source(&self, id: SourceId) {
        if (id.0 as usize) < MAX_SOURCES {
            self.control().voices.remove(id.0);
            self.send(Command::RemoveSource(id));
        }
    }

    /// Start an instance. Handle 0, a bus out of range, a non-finite rate,
    /// gain, pan or release limit (one NaN would silence the whole master
    /// output) and (on the audio side) an empty or removed source are counted as rejected.
    /// Restarting a live handle steal-fades its old instance.
    pub fn start(&self, handle: u64, source: SourceId, bus: u8, params: StartParams) {
        self.send_start(handle, source, bus, params, true);
    }

    /// `start` for an instance the bus tremolo leaves alone (a recording that
    /// has its own, or a noise).
    pub fn start_without_lfo(&self, handle: u64, source: SourceId, bus: u8, params: StartParams) {
        self.send_start(handle, source, bus, params, false);
    }

    fn send_start(&self, handle: u64, source: SourceId, bus: u8, params: StartParams, lfo: bool) {
        if handle == 0
            || bus as usize >= MAX_BUSES
            || !params.rate.is_finite()
            || !params.gain.is_finite()
            || !params.pan.is_finite()
            || !params.release_limit_ms.is_finite()
        {
            self.reject();
            return;
        }
        self.send(Command::Start {
            handle,
            source,
            bus,
            params,
            lfo,
        });
    }

    /// Move the instance to a new pan over `PAN_RAMP_MS`. An unknown handle
    /// and a non-finite pan are ignored.
    pub fn set_pan(&self, handle: u64, pan: f32) {
        if handle != 0 && pan.is_finite() {
            self.send(Command::SetPan { handle, pan });
        }
    }

    /// Change the release limit of a held instance (0 or less = the full
    /// release), heard at its key up. An instance already releasing, an
    /// unknown handle and a non-finite limit are ignored.
    pub fn set_release_limit(&self, handle: u64, ms: f32) {
        if handle != 0 && ms.is_finite() {
            self.send(Command::SetReleaseLimit { handle, ms });
        }
    }

    pub fn release(&self, handle: u64) {
        self.send(Command::Release(handle));
    }

    pub fn release_all(&self) {
        self.send(Command::ReleaseAll);
    }

    /// Clamped to 0..=1; non-finite values are ignored. Ramped over 10 ms.
    pub fn set_master(&self, value: f32) {
        if value.is_finite() {
            self.send(Command::SetMaster(value.clamp(0.0, 1.0)));
        }
    }

    /// Start or stop the analysis tap; starting drops what was left in it.
    pub fn set_tap(&self, on: bool) {
        if on {
            let mut tap = self.tap.lock().unwrap_or_else(|e| e.into_inner());
            while tap.pop().is_ok() {}
        }
        self.send(Command::SetTap(on));
    }

    /// Move tapped frames into `out`, 4 values each (dry, wet, left, right);
    /// returns how many frames were written.
    pub fn read_tap(&self, out: &mut [f32]) -> usize {
        let mut tap = self.tap.lock().unwrap_or_else(|e| e.into_inner());
        let mut frames = 0;
        for slot in out.chunks_exact_mut(4) {
            match tap.pop() {
                Ok(frame) => slot.copy_from_slice(&frame),
                Err(_) => break,
            }
            frames += 1;
        }
        frames
    }

    /// A gentle high shelf on the summed buses and the reverb send: centre
    /// 1..10 kHz, cut 0..18 dB (0 = off); non-finite values are ignored.
    pub fn set_treble(&self, hz: f32, cut_db: f32) {
        if hz.is_finite() && cut_db.is_finite() {
            self.send(Command::SetTreble {
                hz: hz.clamp(1000.0, 10_000.0),
                cut_db: cut_db.clamp(0.0, 18.0),
            });
        }
    }

    /// Install a reverb impulse (stereo; a mono impulse passes the same data
    /// twice). Built here, on the calling thread, never on the audio thread.
    /// Empty input switches the reverb off. The wet signal is delayed by one
    /// `BLOCK`; the impulse is cross-faded in.
    pub fn set_reverb(&self, left: &[f32], right: &[f32]) {
        let convolver = Convolver::new(left, right).map(Box::new);
        self.send(Command::SetReverb(convolver));
    }

    /// Switch the reverb off (the tail fades out).
    pub fn clear_reverb(&self) {
        self.send(Command::SetReverb(None));
    }

    /// Stereo width of the reverb signal, clamped to 0..=2 (1 = unchanged);
    /// non-finite values are ignored. Ramped over 10 ms.
    pub fn set_reverb_width(&self, width: f32) {
        if width.is_finite() {
            self.send(Command::SetReverbWidth(width.clamp(0.0, 2.0)));
        }
    }

    /// Dry and room (reverb) gains, each clamped to 0..=1.5; non-finite
    /// values are ignored. Ramped over 10 ms.
    pub fn set_mix(&self, dry: f32, room: f32) {
        if dry.is_finite() && room.is_finite() {
            self.send(Command::SetMix {
                dry: dry.clamp(0.0, 1.5),
                room: room.clamp(0.0, 1.5),
            });
        }
    }

    /// The limit in force (the last one asked for, clamped).
    pub fn max_polyphony(&self) -> u32 {
        self.max_polyphony.load(Ordering::Relaxed)
    }

    /// Clamped to 1..=MAX_POLYPHONY; applies from the next start.
    pub fn set_max_polyphony(&self, n: u32) {
        let n = n.clamp(1, MAX_POLYPHONY);
        self.max_polyphony.store(n, Ordering::Relaxed);
        self.send(Command::SetMaxPolyphony(n));
    }

    /// Changes ramp steps and `BlockCtx.sample_rate` only; instances keep playing.
    pub fn set_sample_rate(&self, rate: u32) {
        if rate > 0 {
            self.send(Command::SetSampleRate(rate));
        }
    }

    /// Live parameter block of a voice (`block` = voice id). Longer than
    /// `PARAM_BLOCK_LEN` is truncated, shorter is zero-padded, non-finite -> 0.
    pub fn set_param_block(&self, block: u16, values: &[f32], glide: bool) {
        if (block as usize) < MAX_PARAM_BLOCKS {
            let mut v = [0.0f32; PARAM_BLOCK_LEN];
            for (d, &s) in v.iter_mut().zip(values) {
                *d = if s.is_finite() { s } else { 0.0 };
            }
            self.send(Command::SetParams {
                block,
                values: v,
                glide,
            });
        }
    }

    pub fn set_bus_param(&self, bus: u8, param: BusParam, value: f32) {
        if (bus as usize) < MAX_BUSES {
            self.send(Command::SetBusParam { bus, param, value });
        }
    }

    /// Push the backlog into the ring and drop collected sources.
    pub fn flush(&self) {
        let mut c = self.control();
        c.push_backlog();
        self.housekeeping(&mut c);
    }

    /// Render interleaved frames (`channels` 1 or 2) into `out`. Audio side:
    /// a second thread entering while one is inside gets silence and a
    /// `rejected` count, as does a bad channel count or length.
    pub fn render(&self, out: &mut [f32], channels: usize) {
        let started = Instant::now();
        let Some(mut audio) = self.audio.try_enter() else {
            out.fill(0.0);
            self.reject();
            return;
        };
        if !(channels == 1 || channels == 2) || out.len() % channels != 0 {
            out.fill(0.0);
            self.reject();
            return;
        }
        audio.render(out, channels);
        drop(audio);
        self.stats
            .record_render(started.elapsed().as_nanos().min(u64::MAX as u128) as u64);
    }

    /// Counters; reading resets `render_ns_max`.
    pub fn stats(&self) -> StatsSnapshot {
        self.stats.snapshot()
    }

    /// Test hook: pretend a render is in progress (or end the pretence).
    ///
    /// # Safety
    /// `busy = false` must not be called while a thread is inside `render`:
    /// that would admit a second thread and give two `&mut Renderer`.
    #[doc(hidden)]
    pub unsafe fn debug_set_audio_busy(&self, busy: bool) {
        self.audio.busy.store(busy, Ordering::SeqCst);
    }

    /// Test hook: did the bus modulate pitch in the last block? `false` while
    /// a render is in progress.
    #[doc(hidden)]
    pub fn debug_bus_pitch_active(&self, bus: u8) -> bool {
        self.audio.try_enter().is_some_and(|a| {
            a.buses
                .get(bus as usize)
                .is_some_and(|b| b.pitch(0).is_some())
        })
    }

    /// Test hook: render jobs run on worker threads (not the audio thread)
    /// since the engine was made.
    #[doc(hidden)]
    pub fn debug_worker_jobs(&self) -> u64 {
        self.stats.worker_jobs.load(Ordering::Relaxed)
    }
}

/// Worker threads for `EngineConfig.threads` on `cpus` usable CPUs: 0 =
/// `cpus - 1`, at most 7 (so one CPU means none); otherwise `threads - 1`,
/// with `threads` capped at `cpus` and `MAX_RENDER_THREADS`. More render
/// threads than CPUs would only make the audio thread wait for a worker
/// that cannot run.
fn worker_count(threads: usize, cpus: usize) -> usize {
    let cpus = cpus.max(1);
    if threads == 0 {
        (cpus - 1).min(7)
    } else {
        threads.min(cpus).min(MAX_RENDER_THREADS) - 1
    }
}

/// Accumulators per participant: two per bus, the second for voices that
/// skip the tremolo.
const LANES: usize = MAX_BUSES * 2;
/// Floats of one participant's accumulators: per lane `BLOCK` left samples,
/// then `BLOCK` right samples.
const ACC_LEN: usize = LANES * 2 * BLOCK;
/// Floats per participant: its accumulators, then its scratch (left, right).
const STRIDE: usize = ACC_LEN + 2 * BLOCK;
// One bit per lane in a participant's `used` mask.
const _: () = assert!(MAX_BUSES <= 8);

/// Per-participant buffers of the parallel step 4, all allocated in `new`.
struct RenderWork {
    /// `participants * STRIDE` floats.
    buf: Box<[f32]>,
    /// Per participant: bit b set = bus b of its accumulators holds this
    /// block's sum (buses it never touched are not even zeroed).
    used: Box<[AtomicU16]>,
    /// Next chunk of `RENDER_CHUNK` dense entries to hand out.
    next_chunk: AtomicUsize,
}

impl RenderWork {
    fn new(participants: usize) -> RenderWork {
        RenderWork {
            buf: vec![0.0; participants * STRIDE].into_boxed_slice(),
            used: (0..participants).map(|_| AtomicU16::new(0)).collect(),
            next_chunk: AtomicUsize::new(0),
        }
    }

    /// Sum the first `participants` accumulators into participant 0's, bus
    /// by bus in participant order, so the result does not depend on which
    /// thread finished first.
    fn gather(&mut self, participants: usize, frames: usize) {
        let (first, rest) = self.buf.split_at_mut(STRIDE);
        for lane in 0..LANES {
            let bit = 1u16 << lane;
            let at = lane * 2 * BLOCK;
            let (dl, dr) = first[at..at + 2 * BLOCK].split_at_mut(BLOCK);
            let (dl, dr) = (&mut dl[..frames], &mut dr[..frames]);
            if self.used[0].load(Ordering::Relaxed) & bit == 0 {
                dl.fill(0.0);
                dr.fill(0.0);
            }
            for p in 1..participants {
                if self.used[p].load(Ordering::Relaxed) & bit == 0 {
                    continue;
                }
                let src = &rest[(p - 1) * STRIDE + at..(p - 1) * STRIDE + at + 2 * BLOCK];
                let (sl, sr) = src.split_at(BLOCK);
                for (d, s) in dl.iter_mut().zip(&sl[..frames]) {
                    *d += s;
                }
                for (d, s) in dr.iter_mut().zip(&sr[..frames]) {
                    *d += s;
                }
            }
        }
    }
}

/// A raw pointer that render jobs on several threads may hold. Read it with
/// `get` (a closure that named the field would capture the bare pointer,
/// which is not `Sync`).
struct SharedMut<T>(*mut T);

// SAFETY: only a pointer; every dereference is an `unsafe` block that states
// why the access is exclusive.
unsafe impl<T: Send> Sync for SharedMut<T> {}

impl<T> SharedMut<T> {
    fn get(&self) -> *mut T {
        self.0
    }
}

/// Time a `set_pan` change takes.
const PAN_RAMP_MS: f32 = 20.0;

/// Balance law (the far side fades out), scaled so the power stays that of a
/// centred instance.
fn pan_gains(gain: f32, pan: f32) -> (f32, f32) {
    let pan = pan.clamp(-1.0, 1.0);
    let (l, r) = ((1.0 - pan).min(1.0), (1.0 + pan).min(1.0));
    let k = (2.0 / (l * l + r * r)).sqrt();
    (gain * l * k, gain * r * k)
}

/// Frames of a linear ramp of `ms` milliseconds, at least one.
fn ramp_frames(ms: f32, sample_rate: f32) -> f32 {
    (ms * 0.001 * sample_rate).max(1.0)
}

/// Per-frame step of a linear fade from `env` to 0 over `ms`.
fn fade_step(env: f32, ms: f32, sample_rate: f32) -> f32 {
    if env > 0.0 {
        -env / ramp_frames(ms, sample_rate)
    } else {
        -1.0
    }
}

/// Put a slot (just moved to Stolen) into the steal fade and drop its handle,
/// so `HandleMap` never points at a stolen slot (a full pool may reuse it
/// without notice).
fn begin_steal(slot: &mut Slot, handles: &mut HandleMap, sample_rate: f32) {
    if slot.handle != 0 {
        handles.remove(slot.handle);
        slot.handle = 0;
    }
    slot.env_step = fade_step(slot.env, STEAL_FADE_MS, sample_rate);
}

/// Render one instance and add it, under its envelope and gains, to its bus
/// accumulator. Touches only `slot`, the scratch and the accumulator, so
/// slots can be rendered on several threads with their own buffers. Sets
/// `slot.finished` when the instance has ended.
fn render_slot(
    slot: &mut Slot,
    src: &dyn Source,
    ctx: &BlockCtx,
    scratch: (&mut [f32], &mut [f32]),
    acc: (&mut [f32], &mut [f32]),
) {
    let frames = ctx.frames;
    let (sl, sr) = scratch;
    let (al, ar) = acc;
    let n = src.render(&mut slot.voice, ctx, sl, sr).min(frames);
    let (gl, gr) = (slot.gain_l, slot.gain_r);
    let mut env = slot.env;
    let mut step = slot.env_step;
    let frames_in = al[..n]
        .iter_mut()
        .zip(&mut ar[..n])
        .zip(sl[..n].iter().zip(&sr[..n]));
    if step == 0.0 && slot.pan_left == 0 {
        let (a, b) = (env * gl, env * gr);
        for ((ol, or), (&xl, &xr)) in frames_in {
            *ol += xl * a;
            *or += xr * b;
        }
    } else {
        // A fade snaps to 0 within half a step, so f32 rounding never leaves
        // a residue sounding into the next block.
        let snap = if step < 0.0 { -0.5 * step } else { 0.0 };
        let (mut gl, mut gr, mut left) = (gl, gr, slot.pan_left);
        for ((ol, or), (&xl, &xr)) in frames_in {
            env += step;
            if env >= 1.0 {
                env = 1.0;
            } else if env < snap {
                env = 0.0;
            }
            if left > 0 {
                left -= 1;
                if left == 0 {
                    (gl, gr) = (slot.to_l, slot.to_r);
                } else {
                    gl += slot.step_l;
                    gr += slot.step_r;
                }
            }
            *ol += xl * env * gl;
            *or += xr * env * gr;
        }
        (slot.gain_l, slot.gain_r, slot.pan_left) = (gl, gr, left);
        if step > 0.0 && env >= 1.0 {
            step = 0.0;
        } else if step < 0.0 && env <= 0.0 {
            slot.finished = true;
        }
    }
    if n < frames {
        slot.finished = true;
    }
    slot.env = env;
    slot.env_step = step;
}

/// The audio side. Everything is allocated in `new`.
struct Renderer {
    commands: Consumer<Command>,
    garbage: Producer<Garbage>,
    sources: Box<[Option<Arc<dyn Source>>]>,
    /// Non-free slots per source.
    refcount: Box<[u32]>,
    /// Removed; waits for its last slot (and, if the garbage ring was full, for room).
    retiring: Box<[bool]>,
    /// Retired ids whose garbage push found the ring full (a stack).
    pending: Box<[u32]>,
    pending_len: usize,
    pool: SlotPool,
    handles: HandleMap,
    buses: Box<[Bus]>,
    limiter: Limiter,
    master: SmoothedGain,
    treble: Shelf,
    treble_send: Shelf,
    tap: Option<Producer<TapFrame>>,
    tapping: bool,
    /// The dry mono of the block, kept while the reverb is added.
    tap_dry: Box<[f32]>,
    reverb: Reverb,
    width: Width,
    pub(crate) reverb_garbage: Option<Producer<Box<Convolver>>>,
    dry: SmoothedGain,
    room: SmoothedGain,
    wet_l: Box<[f32]>,
    wet_r: Box<[f32]>,
    /// The reverb input: each bus times its send.
    send_l: Box<[f32]>,
    send_r: Box<[f32]>,
    sample_rate: f32,
    params: ParamTable,
    rng: u64,
    /// Step 4 helpers; participant 0 (the audio thread) also holds the
    /// summed bus accumulators.
    workers: WorkerPool,
    work: RenderWork,
    mix_l: Box<[f32]>,
    mix_r: Box<[f32]>,
    stats: Arc<SharedStats>,
}

impl Renderer {
    fn new(
        cfg: &EngineConfig,
        commands: Consumer<Command>,
        garbage: Producer<Garbage>,
        stats: Arc<SharedStats>,
        workers: WorkerPool,
    ) -> Renderer {
        let sample_rate = cfg.sample_rate.max(1) as f32;
        let mut pool = SlotPool::new();
        pool.set_limit(cfg.max_polyphony.clamp(1, MAX_POLYPHONY));
        let zeros = |n: usize| vec![0.0f32; n].into_boxed_slice();
        Renderer {
            commands,
            garbage,
            sources: (0..MAX_SOURCES).map(|_| None).collect(),
            refcount: vec![0; MAX_SOURCES].into_boxed_slice(),
            retiring: vec![false; MAX_SOURCES].into_boxed_slice(),
            pending: vec![0; MAX_SOURCES].into_boxed_slice(),
            pending_len: 0,
            pool,
            handles: HandleMap::new(),
            buses: (0..MAX_BUSES).map(|_| Bus::new(sample_rate)).collect(),
            limiter: Limiter::new(sample_rate),
            master: SmoothedGain::new(1.0, sample_rate),
            treble: Shelf::with_slope(ShelfKind::High, 3000.0, TREBLE_SLOPE),
            treble_send: Shelf::with_slope(ShelfKind::High, 3000.0, TREBLE_SLOPE),
            tap: None,
            tapping: false,
            tap_dry: zeros(BLOCK),
            reverb: Reverb::new(sample_rate),
            width: Width::new(sample_rate),
            reverb_garbage: None,
            dry: SmoothedGain::new(1.0, sample_rate),
            room: SmoothedGain::new(0.0, sample_rate),
            wet_l: zeros(BLOCK),
            wet_r: zeros(BLOCK),
            send_l: zeros(BLOCK),
            send_r: zeros(BLOCK),
            sample_rate,
            params: ParamTable::new(),
            // xorshift64* must not start at 0.
            rng: if cfg.seed == 0 {
                0x9E37_79B9_7F4A_7C15
            } else {
                cfg.seed
            },
            work: RenderWork::new(workers.workers() + 1),
            workers,
            mix_l: zeros(BLOCK),
            mix_r: zeros(BLOCK),
            stats,
        }
    }

    /// xorshift64*, mapped to [0, 1).
    fn next_random(&mut self) -> f64 {
        let mut x = self.rng;
        x ^= x >> 12;
        x ^= x << 25;
        x ^= x >> 27;
        self.rng = x;
        (x.wrapping_mul(0x2545_F491_4F6C_DD1D) >> 11) as f64 / (1u64 << 53) as f64
    }

    fn render(&mut self, out: &mut [f32], channels: usize) {
        let total = out.len() / channels;
        let mut done = 0;
        while done < total {
            let frames = (total - done).min(BLOCK);
            self.block(frames);
            let dst = &mut out[done * channels..(done + frames) * channels];
            let mix = self.mix_l[..frames].iter().zip(&self.mix_r[..frames]);
            if channels == 2 {
                for (f, (&l, &r)) in dst.chunks_exact_mut(2).zip(mix) {
                    f[0] = l;
                    f[1] = r;
                }
            } else {
                for (o, (&l, &r)) in dst.iter_mut().zip(mix) {
                    *o = 0.5 * (l + r);
                }
            }
            done += frames;
        }
        self.stats
            .active
            .store(self.pool.active(), Ordering::Relaxed);
    }

    /// Steps 1-7 and 9 of the block flow; the mix ends in `mix_l`/`mix_r`.
    fn block(&mut self, frames: usize) {
        // 1. Subnormals flush to zero for the whole block.
        let _ftz = FtzGuard::new();
        // 2. Commands, then garbage that found the ring full last time.
        self.drain_commands();
        self.retry_pending();
        // 3. Live parameters, then bus modulation for this block.
        self.params.advance(frames, self.sample_rate);
        for bus in self.buses.iter_mut() {
            bus.prepare(frames);
        }
        // 4. Instances, on the worker pool when there are enough of them.
        let participants = self.render_slots(frames);
        self.work.gather(participants, frames);
        // 5-6. Buses, sum, master.
        let (mix_l, mix_r) = (&mut self.mix_l[..frames], &mut self.mix_r[..frames]);
        mix_l.fill(0.0);
        mix_r.fill(0.0);
        let (send_l, send_r) = (&mut self.send_l[..frames], &mut self.send_r[..frames]);
        send_l.fill(0.0);
        send_r.fill(0.0);
        for (bus, chunk) in self
            .buses
            .iter_mut()
            .zip(self.work.buf[..ACC_LEN].chunks_exact_mut(4 * BLOCK))
        {
            let (shaken, dry) = chunk.split_at_mut(2 * BLOCK);
            let (al, ar) = shaken.split_at_mut(BLOCK);
            let (al, ar) = (&mut al[..frames], &mut ar[..frames]);
            let (dl, dr) = dry.split_at(BLOCK);
            bus.process_with_dry(al, ar, Some((&dl[..frames], &dr[..frames])));
            bus.add_send(al, ar, send_l, send_r);
            for ((ml, mr), (&l, &r)) in mix_l
                .iter_mut()
                .zip(mix_r.iter_mut())
                .zip(al.iter().zip(ar.iter()))
            {
                *ml += l;
                *mr += r;
            }
        }
        let rate = self.sample_rate;
        self.treble.process(mix_l, mix_r, rate);
        self.treble_send.process(send_l, send_r, rate);
        // 6b. Reverb: wet = convolution of the bus sends; out = dry*sum + room*wet.
        if self.reverb.is_active() {
            let (wet_l, wet_r) = (&mut self.wet_l[..frames], &mut self.wet_r[..frames]);
            self.reverb.process(send_l, send_r, wet_l, wet_r);
            self.room.process(wet_l, wet_r);
            self.width.process(wet_l, wet_r);
            self.dry.process(mix_l, mix_r);
            if self.tapping {
                keep_mono(&mut self.tap_dry, mix_l, mix_r);
            }
            for ((ml, mr), (&wl, &wr)) in mix_l
                .iter_mut()
                .zip(mix_r.iter_mut())
                .zip(wet_l.iter().zip(wet_r.iter()))
            {
                *ml += wl;
                *mr += wr;
            }
            if let Some(done) = self.reverb.take_finished() {
                Self::retire_convolver(&mut self.reverb_garbage, done);
            }
        } else {
            self.dry.process(mix_l, mix_r);
            if self.tapping {
                keep_mono(&mut self.tap_dry, mix_l, mix_r);
            }
        }
        self.master.process(mix_l, mix_r);
        if self.tapping {
            if let Some(tap) = self.tap.as_mut() {
                let wet = self.reverb.is_active();
                for i in 0..frames {
                    let reverb = if wet {
                        0.5 * (self.wet_l[i] + self.wet_r[i])
                    } else {
                        0.0
                    };
                    if tap.push([self.tap_dry[i], reverb, mix_l[i], mix_r[i]]).is_err() {
                        break;
                    }
                }
            }
        }
        // 7. Output peak (before the limiter, so values past its threshold show
        // how hard it works), then the limiter.
        let peak = mix_l
            .iter()
            .chain(mix_r.iter())
            .filter(|x| x.is_finite())
            .fold(0.0f32, |m, &x| m.max(x.abs()));
        self.stats
            .output_peak_milli
            .fetch_max((peak * 1000.0).min(u32::MAX as f32) as u32, Ordering::Relaxed);
        if self.limiter.process(mix_l, mix_r) {
            self.stats.limiter_hits.fetch_add(1, Ordering::Relaxed);
        }
        if self.limiter.had_non_finite() {
            self.stats.rejected.fetch_add(1, Ordering::Relaxed);
        }
        // 9. (8, the output, is written by the caller from the mix.)
        self.free_finished();
    }

    /// Step 4: every non-free slot into its bus accumulator, in its
    /// participant's own accumulators; returns how many participants may
    /// have taken part (their `used` masks are this block's). The chunks are
    /// shared dynamically, so the audio thread renders whatever the workers
    /// do not (all of it if none wakes in time). Slots that end only get
    /// `finished` set; freeing them stays on the audio thread (step 9).
    fn render_slots(&mut self, frames: usize) -> usize {
        let Renderer {
            sources,
            pool,
            buses,
            workers,
            work,
            sample_rate,
            stats,
            params,
            ..
        } = self;
        let sample_rate = *sample_rate;
        let params: &ParamTable = params;
        let sources: &[Option<Arc<dyn Source>>] = sources;
        let stats: &SharedStats = stats;
        // Immutable borrows of the buses, released before they are processed.
        let pitches: [Option<&[f32]>; MAX_BUSES] = std::array::from_fn(|b| buses[b].pitch(frames));
        let (dense, slots) = pool.render_view();
        let slots = SharedMut(slots);
        let buf = SharedMut(work.buf.as_mut_ptr());
        let (used, next_chunk) = (&*work.used, &work.next_chunk);
        // Published to the workers by `run` (its epoch is a Release). A
        // worker that wakes too late skips the block and leaves its mask
        // as reset here, so `gather` ignores its accumulators.
        next_chunk.store(0, Ordering::Relaxed);
        for mask in used {
            mask.store(0, Ordering::Relaxed);
        }
        let job = |p: usize| {
            // SAFETY: `buf` holds `participants * STRIDE` floats and `p` is a
            // participant index, so the range is in bounds. Each participant
            // (one thread each, see `WorkerPool::run`) touches only range `p`,
            // and nothing else uses `work.buf` until `run` has returned.
            let mine = unsafe { std::slice::from_raw_parts_mut(buf.get().add(p * STRIDE), STRIDE) };
            let (acc, scratch) = mine.split_at_mut(ACC_LEN);
            let (scratch_l, scratch_r) = scratch.split_at_mut(BLOCK);
            let mut mask = 0u16;
            loop {
                // Relaxed is enough: the read-modify-writes of one atomic are
                // totally ordered, so each chunk index goes to one participant.
                let start = next_chunk.fetch_add(1, Ordering::Relaxed) * RENDER_CHUNK;
                if start >= dense.len() {
                    break;
                }
                for &s in &dense[start..(start + RENDER_CHUNK).min(dense.len())] {
                    // SAFETY: the dense list holds distinct slot indices below
                    // SLOT_CAPACITY (`render_view`), and the chunk counter gives
                    // each dense range to exactly one participant, so this is
                    // the only reference to slot `s` on any thread. The pool is
                    // borrowed mutably for the whole step, so nothing else
                    // touches the slots until `run` (or `job(0)`) has returned.
                    let slot = unsafe { &mut *slots.get().add(s as usize) };
                    let Some(src) = sources[slot.source.0 as usize].as_deref() else {
                        // Unreachable (a non-free slot holds a reference); end it quietly.
                        slot.finished = true;
                        continue;
                    };
                    let bus = slot.bus as usize;
                    let lane = bus * 2 + usize::from(!slot.lfo);
                    let ctx = BlockCtx {
                        sample_rate,
                        frames,
                        pitch: if slot.lfo { pitches[bus] } else { None },
                        params,
                    };
                    let (al, ar) = acc[lane * 2 * BLOCK..(lane + 1) * 2 * BLOCK].split_at_mut(BLOCK);
                    let (al, ar) = (&mut al[..frames], &mut ar[..frames]);
                    if mask & (1 << lane) == 0 {
                        mask |= 1 << lane;
                        al.fill(0.0);
                        ar.fill(0.0);
                    }
                    render_slot(
                        slot,
                        src,
                        &ctx,
                        (&mut scratch_l[..frames], &mut scratch_r[..frames]),
                        (al, ar),
                    );
                }
            }
            // Read by `gather` after `run` returned (its join is an Acquire).
            used[p].store(mask, Ordering::Relaxed);
            if p != 0 {
                stats.worker_jobs.fetch_add(1, Ordering::Relaxed);
            }
        };
        if workers.workers() > 0 && dense.len() >= PARALLEL_MIN_ACTIVE {
            workers.run(&job);
            workers.workers() + 1
        } else {
            job(0);
            1
        }
    }

    fn drain_commands(&mut self) {
        // Bounded, so a busy control side cannot keep the audio thread here.
        for _ in 0..COMMAND_CAPACITY {
            let Ok(cmd) = self.commands.pop() else {
                break;
            };
            match cmd {
                Command::AddSource(id, src) => self.add_source(id, src),
                Command::RemoveSource(id) => self.remove_source(id),
                Command::Start {
                    handle,
                    source,
                    bus,
                    params,
                    lfo,
                } => self.start(handle, source, bus, &params, lfo),
                Command::SetPan { handle, pan } => self.set_slot_pan(handle, pan),
                Command::SetReleaseLimit { handle, ms } => {
                    if let Some(s) = self.handles.get(handle) {
                        let slot = self.pool.slot_mut(s as usize);
                        if slot.state == SlotState::Sounding {
                            slot.voice.release_limit_ms = ms;
                        }
                    }
                }
                Command::Release(handle) => {
                    if let Some(s) = self.handles.get(handle) {
                        self.release_slot(s as usize);
                    }
                }
                Command::ReleaseAll => {
                    for k in 0..self.pool.active_slots().len() {
                        self.release_slot(self.pool.active_slots()[k] as usize);
                    }
                }
                Command::SetMaster(value) => self.master.set(value),
                Command::SetTap(on) => self.tapping = on,
                Command::SetTreble { hz, cut_db } => {
                    for shelf in [&mut self.treble, &mut self.treble_send] {
                        shelf.set_hz(hz);
                        shelf.set(-cut_db);
                    }
                }
                Command::SetReverb(convolver) => {
                    if let Some(old) = self.reverb.swap(convolver) {
                        Self::retire_convolver(&mut self.reverb_garbage, old);
                    }
                }
                Command::SetReverbWidth(width) => self.width.set(width),
                Command::SetMix { dry, room } => {
                    self.dry.set(dry);
                    self.room.set(room);
                }
                Command::SetMaxPolyphony(n) => self.pool.set_limit(n),
                Command::SetSampleRate(rate) => self.set_sample_rate(rate as f32),
                Command::SetParams {
                    block,
                    values,
                    glide,
                } => self.params.set(block, &values, glide),
                Command::SetBusParam { bus, param, value } => {
                    if let Some(b) = self.buses.get_mut(bus as usize) {
                        b.set_param(param, value);
                    }
                }
            }
        }
    }

    /// Hand a convolver back to the control side to be freed there. A full
    /// ring (never expected: it holds 8) leaks it rather than free here.
    fn retire_convolver(ring: &mut Option<Producer<Box<Convolver>>>, convolver: Box<Convolver>) {
        match ring.as_mut().map(|ring| ring.push(convolver)) {
            Some(Ok(())) => {}
            Some(Err(PushError::Full(c))) => std::mem::forget(c),
            None => {}
        }
    }

    fn add_source(&mut self, id: SourceId, src: Arc<dyn Source>) {
        let i = id.0 as usize;
        // Ids are handed out only once the audio side has emptied them (they
        // come back through the garbage ring), so the entry is empty.
        debug_assert!(self.sources[i].is_none() && self.refcount[i] == 0);
        if let Some(old) = self.sources[i].replace(src) {
            // Unreachable; never free on the audio thread.
            std::mem::forget(old);
        }
        self.retiring[i] = false;
    }

    fn remove_source(&mut self, id: SourceId) {
        let i = id.0 as usize;
        if i >= MAX_SOURCES || self.sources[i].is_none() || self.retiring[i] {
            return;
        }
        self.retiring[i] = true;
        for k in 0..self.pool.active_slots().len() {
            let s = self.pool.active_slots()[k] as usize;
            if self.pool.slot(s).source == id {
                self.steal_slot(s);
            }
        }
        if self.refcount[i] == 0 {
            self.retire(i);
        }
    }

    /// Move a retiring source with no slots left into the garbage ring, or
    /// onto the pending stack if the ring is full.
    fn retire(&mut self, i: usize) {
        if !self.try_push_garbage(i) {
            self.pending[self.pending_len] = i as u32;
            self.pending_len += 1;
        }
    }

    fn try_push_garbage(&mut self, i: usize) -> bool {
        let Some(src) = self.sources[i].take() else {
            return true;
        };
        match self.garbage.push((SourceId(i as u32), src)) {
            Ok(()) => {
                self.retiring[i] = false;
                true
            }
            Err(PushError::Full((_, src))) => {
                self.sources[i] = Some(src);
                false
            }
        }
    }

    fn retry_pending(&mut self) {
        while self.pending_len > 0 {
            let i = self.pending[self.pending_len - 1] as usize;
            if !self.try_push_garbage(i) {
                break;
            }
            self.pending_len -= 1;
        }
    }

    /// Steal-fade a sounding or releasing slot outside the polyphony limit.
    fn steal_slot(&mut self, s: usize) {
        let slot = self.pool.slot_mut(s);
        if matches!(slot.state, SlotState::Sounding | SlotState::Releasing) {
            begin_steal(slot, &mut self.handles, self.sample_rate);
            self.pool.steal(s);
        }
    }

    /// Return a slot to the pool and drop its reference to the source.
    fn free_slot(&mut self, s: usize) {
        let slot = self.pool.slot(s);
        let (handle, i) = (slot.handle, slot.source.0 as usize);
        if handle != 0 {
            self.handles.remove(handle);
        }
        self.pool.free(s);
        debug_assert!(self.refcount[i] > 0);
        self.refcount[i] = self.refcount[i].saturating_sub(1);
        if self.refcount[i] == 0 && self.retiring[i] {
            self.retire(i);
        }
    }

    /// Step 9: free every slot whose instance ended in this block.
    fn free_finished(&mut self) {
        let mut k = 0;
        while k < self.pool.active_slots().len() {
            let s = self.pool.active_slots()[k] as usize;
            if self.pool.slot(s).finished {
                // Swap-remove: the last dense entry moves to k.
                self.free_slot(s);
            } else {
                k += 1;
            }
        }
    }

    fn start(&mut self, handle: u64, source: SourceId, bus: u8, params: &StartParams, lfo: bool) {
        let i = source.0 as usize;
        let usable = i < MAX_SOURCES && self.sources[i].is_some() && !self.retiring[i];
        if !usable || handle == 0 || bus as usize >= MAX_BUSES {
            self.stats.rejected.fetch_add(1, Ordering::Relaxed);
            return;
        }
        if let Some(old) = self.handles.get(handle) {
            self.steal_slot(old as usize);
        }
        if self.pool.free_count() == 0 {
            // Reclaim the oldest fading slot here, not inside `acquire`, so
            // its source reference is released.
            if let Some(s) = self.pool.oldest_stolen() {
                self.free_slot(s);
            }
        }
        let random = self.next_random();
        let Renderer {
            sources,
            refcount,
            pool,
            handles,
            sample_rate,
            stats,
            ..
        } = self;
        let sample_rate = *sample_rate;
        let mut stolen = 0u64;
        let s = pool.acquire(|victim| {
            begin_steal(victim, handles, sample_rate);
            stolen += 1;
        });
        if stolen > 0 {
            stats.stolen_total.fetch_add(stolen, Ordering::Relaxed);
        }
        let Some(src) = sources[i].as_deref() else {
            unreachable!("checked above");
        };
        let slot = pool.slot_mut(s);
        slot.source = source;
        slot.lfo = lfo;
        slot.bus = bus;
        slot.handle = handle;
        slot.gain = params.gain;
        (slot.gain_l, slot.gain_r) = pan_gains(params.gain, params.pan);
        let attack = src.attack_ms() * 0.001 * sample_rate;
        if attack >= 1.0 {
            slot.env = 0.0;
            slot.env_step = 1.0 / attack;
        } else {
            slot.env = 1.0;
            slot.env_step = 0.0;
        }
        src.start(&mut slot.voice, params, random);
        refcount[i] += 1;
        handles.insert(handle, s as u32);
    }

    /// Ramp from the current gains, so a change during a ramp never jumps.
    fn set_slot_pan(&mut self, handle: u64, pan: f32) {
        let Some(s) = self.handles.get(handle) else {
            return;
        };
        let frames = ramp_frames(PAN_RAMP_MS, self.sample_rate).round().max(1.0);
        let slot = self.pool.slot_mut(s as usize);
        (slot.to_l, slot.to_r) = pan_gains(slot.gain, pan);
        slot.step_l = (slot.to_l - slot.gain_l) / frames;
        slot.step_r = (slot.to_r - slot.gain_r) / frames;
        slot.pan_left = frames as u32;
    }

    /// Key up of a sounding slot; others are left alone.
    fn release_slot(&mut self, s: usize) {
        if self.pool.slot(s).state != SlotState::Sounding {
            return;
        }
        self.pool.release(s);
        let slot = self.pool.slot_mut(s);
        let Some(src) = self.sources[slot.source.0 as usize].as_deref() else {
            return;
        };
        slot.voice.released = true;
        match src.release_mode() {
            ReleaseMode::Ramp { ms } => {
                slot.env_step = fade_step(slot.env, ms, self.sample_rate);
            }
            // The envelope keeps its course; the source ends with a short render.
            ReleaseMode::Source => src.release(&mut slot.voice),
        }
    }

    fn set_sample_rate(&mut self, rate: f32) {
        let ratio = self.sample_rate / rate;
        for k in 0..self.pool.active_slots().len() {
            let s = self.pool.active_slots()[k] as usize;
            self.pool.slot_mut(s).env_step *= ratio;
        }
        for bus in self.buses.iter_mut() {
            bus.set_sample_rate(rate);
        }
        self.master.set_sample_rate(rate);
        self.dry.set_sample_rate(rate);
        self.room.set_sample_rate(rate);
        self.reverb.set_sample_rate(rate);
        self.width.set_sample_rate(rate);
        self.limiter.set_sample_rate(rate);
        self.sample_rate = rate;
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::table::TableSource;

    #[test]
    fn worker_count_follows_the_usable_cpus() {
        // Automatic: one per CPU besides the audio thread, at most 7.
        assert_eq!(worker_count(0, 1), 0);
        assert_eq!(worker_count(0, 2), 1);
        assert_eq!(worker_count(0, 8), 7);
        assert_eq!(worker_count(0, 32), 7);
        // Explicit: threads - 1, never more threads than CPUs.
        assert_eq!(worker_count(1, 8), 0);
        assert_eq!(worker_count(4, 8), 3);
        assert_eq!(worker_count(4, 2), 1);
        assert_eq!(worker_count(4, 1), 0);
        assert_eq!(worker_count(100, 8), 7);
        assert_eq!(worker_count(1000, 1000), MAX_RENDER_THREADS - 1);
        // A bogus CPU count of 0 counts as 1.
        assert_eq!(worker_count(0, 0), 0);
        assert_eq!(worker_count(4, 0), 0);
    }

    fn render_with(threads: usize, hold: bool) -> (Vec<f32>, u64, usize) {
        let e = Engine::new(EngineConfig {
            sample_rate: 48000,
            max_polyphony: 2048,
            threads,
            seed: 7,
        });
        if hold {
            e.audio.try_enter().unwrap().workers.hold_workers(true);
        }
        let data: Box<[f32]> = (0..2048)
            .map(|i| (std::f64::consts::TAU * i as f64 / 2048.0).sin() as f32)
            .collect();
        let s = e
            .add_source(Arc::new(TableSource::new(data, 8.0, 20.0).unwrap()))
            .unwrap();
        for h in 1..=1500u64 {
            let params = StartParams {
                rate: (55.0 + (h % 97) as f64 * 7.0) / 48000.0,
                gain: 0.002,
                pan: 0.0,
                release_limit_ms: 0.0,
            };
            e.start(h, s, (h % 6) as u8, params);
        }
        let mut all = Vec::new();
        for block in 0..10 {
            if block == 4 {
                for h in (1..=1500u64).step_by(3) {
                    e.release(h);
                }
            }
            let mut out = vec![0.0f32; 1024];
            e.render(&mut out, 2);
            all.extend(out);
        }
        let threads = e.stats().threads;
        let jobs = e.debug_worker_jobs();
        if hold {
            e.audio.try_enter().unwrap().workers.hold_workers(false);
        }
        (all, jobs, threads)
    }

    #[test]
    fn audio_thread_renders_everything_when_no_worker_gets_in() {
        let (single, _, _) = render_with(1, false);
        let (held, jobs, threads) = render_with(4, true);
        assert_eq!(threads, 4.min(usable_cpus()));
        assert_eq!(jobs, 0, "no worker passed the gate");
        // The audio thread took every chunk, in order: bit for bit the same.
        assert!(single.iter().any(|&x| x != 0.0));
        assert!(single
            .iter()
            .zip(&held)
            .all(|(a, b)| a.to_bits() == b.to_bits()));
    }

    fn tapped(e: &Engine) -> Vec<TapFrame> {
        let mut out = vec![0.0f32; 4 * 4096];
        let n = e.read_tap(&mut out);
        out.chunks_exact(4).take(n).map(|f| [f[0], f[1], f[2], f[3]]).collect()
    }

    #[test]
    fn tap_follows_the_switch_and_never_blocks() {
        let e = Engine::new(EngineConfig {
            sample_rate: 48000,
            max_polyphony: 16,
            threads: 1,
            seed: 7,
        });
        let mut out = vec![0.0f32; 2 * 512];
        e.render(&mut out, 2);
        assert!(tapped(&e).is_empty());
        e.set_tap(true);
        e.render(&mut out, 2);
        let frames = tapped(&e);
        assert_eq!(frames.len(), 512);
        assert!(frames.iter().all(|f| f[1] == 0.0), "no reverb: nothing wet");
        for _ in 0..200 {
            e.render(&mut out, 2); // more than the ring holds
        }
        e.set_tap(false);
        e.render(&mut out, 2);
        while !tapped(&e).is_empty() {}
        e.render(&mut out, 2);
        assert!(tapped(&e).is_empty());
    }
}
