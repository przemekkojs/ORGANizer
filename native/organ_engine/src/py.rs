//! Python bindings: the `organ_engine` extension module.
//!
//! Rendering and copying run with the GIL released (`Python::detach`). The
//! engine sits in an `Option` behind a `RwLock`: every call holds a read lock
//! for its duration (uncontended, so the audio path never waits unless the
//! process breaks its promise to stop the audio thread first), and `close`
//! takes the write lock, so it cannot free the engine under a running call.
//! The `closed` flag answers later calls without touching the lock.

use std::panic::{self, AssertUnwindSafe};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, RwLock};
use std::time::{SystemTime, UNIX_EPOCH};

use pyo3::buffer::PyBuffer;
use pyo3::exceptions::{PyMemoryError, PyOSError, PyRuntimeError, PyValueError};
use pyo3::prelude::*;

use crate::bus::BusParam;
use crate::engine::{Engine, EngineConfig, EngineError};
use crate::params::{MAX_PARAM_BLOCKS, PARAM_BLOCK_LEN};
use crate::pcm::PcmSource;
use crate::source::{SourceId, StartParams};
use crate::stats::StatsSnapshot;
#[cfg(feature = "synth")]
use crate::synth::{SynthSource, STATIC_LEN, LIVE_LEN, SYNTH_BANDS, SYNTH_TABLE_LEN};
#[cfg(feature = "sampler")]
use crate::sample::{build_sample, to_channels, SampleParts, ShortPart, Storage};
#[cfg(feature = "sampler")]
use crate::sample_load::{read_interleaved, PcmFormat, SampleError};
#[cfg(feature = "sampler")]
use crate::sample_mem::{force_lock_failure, locked_bytes, LockOutcome};
use crate::table::TableSource;
use crate::{MAX_BUSES, MAX_POLYPHONY, MAX_SOURCES, MAX_VOICES, SLOT_CAPACITY};

fn added_id(added: Result<SourceId, EngineError>) -> PyResult<u32> {
    match added {
        Ok(SourceId(id)) => Ok(id),
        Err(e @ EngineError::TooManySources) => Err(PyRuntimeError::new_err(e.to_string())),
        Err(e @ EngineError::TooManyVoices) => Err(PyValueError::new_err(e.to_string())),
    }
}

/// Bumped on every incompatible change; `sound/native.py` checks it.
const API_VERSION: u32 = 17;

fn check_release_limit(ms: f32) -> PyResult<()> {
    if ms.is_finite() && ms >= 0.0 {
        Ok(())
    } else {
        Err(PyValueError::new_err("release_limit_ms must be finite and not negative"))
    }
}

#[cfg(feature = "sampler")]
type Format = (u64, u16, u16, bool, u16, u64);

#[cfg(feature = "sampler")]
/// The dict `Engine.add_sample` takes (see `sound/samples.py`).
#[derive(FromPyObject)]
#[pyo3(from_item_all)]
struct SampleSpecIn {
    attack_path: String,
    attack_format: Format,
    attack_start: u64,
    attack_end: u64,
    loop_start: Option<u64>,
    loop_end: Option<u64>,
    loop_xfade: usize,
    /// (start, end, crossfade) in file frames; empty or all the loops.
    loops: Vec<(u64, u64, usize)>,
    release_path: Option<String>,
    release_format: Option<Format>,
    release_start: u64,
    release_end: u64,
    release_rate_mul: f32,
    release_xfade_ms: f32,
    period: Option<f32>,
    storage_bits: u32,
    lock: bool,
    short_releases: Vec<ShortReleaseIn>,
}

#[cfg(feature = "sampler")]
/// One entry of `short_releases`: the release of a key held at most `max_hold_ms`.
#[derive(FromPyObject)]
#[pyo3(from_item_all)]
struct ShortReleaseIn {
    max_hold_ms: f32,
    path: String,
    format: Format,
    start: u64,
    end: u64,
    rate_mul: f32,
    xfade_ms: f32,
}

#[cfg(feature = "sampler")]
fn pcm(f: Format) -> PcmFormat {
    PcmFormat { data_offset: f.0, channels: f.1, bits: f.2, float: f.3, block_align: f.4, frames: f.5 }
}

#[cfg(feature = "sampler")]
fn sample_err(e: SampleError) -> PyErr {
    match e {
        SampleError::Io(m) => PyOSError::new_err(m),
        SampleError::Format(m) => PyValueError::new_err(m),
        SampleError::Alloc(n) => PyMemoryError::new_err(format!("cannot allocate {n} bytes")),
    }
}

fn closed_error() -> PyErr {
    PyRuntimeError::new_err("engine closed")
}

/// Engine counters; reading them with `Engine.stats()` resets `render_ns_max`.
#[pyclass(frozen, get_all, name = "EngineStats", module = "organ_engine")]
struct PyEngineStats {
    active: u32,
    stolen_total: u64,
    limiter_hits: u64,
    rejected: u64,
    render_ns_last: u64,
    render_ns_max: u64,
    backlog: usize,
    sources: u32,
    source_bytes: u64,
    threads: usize,
    output_peak_milli: u32,
}

impl From<StatsSnapshot> for PyEngineStats {
    fn from(s: StatsSnapshot) -> Self {
        PyEngineStats {
            active: s.active,
            stolen_total: s.stolen_total,
            limiter_hits: s.limiter_hits,
            rejected: s.rejected,
            render_ns_last: s.render_ns_last,
            render_ns_max: s.render_ns_max,
            backlog: s.backlog,
            sources: s.sources,
            source_bytes: s.source_bytes,
            threads: s.threads,
            output_peak_milli: s.output_peak_milli,
        }
    }
}

#[pyclass(frozen, name = "Engine", module = "organ_engine")]
struct PyEngine {
    engine: RwLock<Option<Engine>>,
    closed: AtomicBool,
    /// A render panicked: the renderer may be half-updated, so every later
    /// render writes silence.
    poisoned: AtomicBool,
}

impl PyEngine {
    /// Run `f` on the open engine; works with or without the GIL.
    fn with<R>(&self, f: impl FnOnce(&Engine) -> R) -> PyResult<R> {
        if self.closed.load(Ordering::Acquire) {
            return Err(closed_error());
        }
        // Only `close` writes, and dropping an engine does not leave it
        // half-done, so a poisoned lock is still usable.
        let guard = self.engine.read().unwrap_or_else(|e| e.into_inner());
        guard.as_ref().map(f).ok_or_else(closed_error)
    }
}

fn bus_index(bus: usize) -> PyResult<u8> {
    if bus < MAX_BUSES {
        Ok(bus as u8)
    } else {
        Err(PyValueError::new_err(format!(
            "bus {bus} out of range (0..{MAX_BUSES})"
        )))
    }
}

fn f32_buffer(obj: &Bound<'_, PyAny>, what: &str) -> PyResult<PyBuffer<f32>> {
    PyBuffer::<f32>::get(obj)
        .map_err(|e| PyValueError::new_err(format!("{what} must be a float32 buffer: {e}")))
}

#[pymethods]
impl PyEngine {
    /// `threads` = render threads including the audio thread (0 = one per
    /// usable CPU, at most 8); `seed=None` seeds the start phases from the
    /// system time.
    #[new]
    #[pyo3(signature = (sample_rate, max_polyphony, threads = 0, seed = None))]
    fn new(
        sample_rate: u32,
        max_polyphony: u32,
        threads: usize,
        seed: Option<u64>,
    ) -> PyResult<Self> {
        if sample_rate == 0 {
            return Err(PyValueError::new_err("sample_rate must be positive"));
        }
        let seed = seed.unwrap_or_else(|| {
            SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .map(|d| d.as_nanos() as u64)
                .unwrap_or(0)
        });
        let engine = Engine::new(EngineConfig {
            sample_rate,
            max_polyphony,
            threads,
            seed,
        });
        Ok(PyEngine {
            engine: RwLock::new(Some(engine)),
            closed: AtomicBool::new(false),
            poisoned: AtomicBool::new(false),
        })
    }

    /// Register one wavetable cycle (1-D C-contiguous float32, length a power
    /// of two, at least 2); returns its source id. The copy is made with the
    /// GIL released.
    #[pyo3(signature = (data, attack_ms = 8.0, release_ms = 60.0))]
    fn add_table(
        &self,
        py: Python<'_>,
        data: &Bound<'_, PyAny>,
        attack_ms: f32,
        release_ms: f32,
    ) -> PyResult<u32> {
        if self.closed.load(Ordering::Acquire) {
            return Err(closed_error());
        }
        let buf = f32_buffer(data, "table")?;
        if buf.dimensions() != 1 || !buf.is_c_contiguous() {
            return Err(PyValueError::new_err("table must be 1-D and C-contiguous"));
        }
        let len = buf.item_count();
        if len < 2 || !len.is_power_of_two() {
            return Err(PyValueError::new_err(format!(
                "table length {len} must be a power of two and at least 2"
            )));
        }
        if !(attack_ms.is_finite()
            && attack_ms >= 0.0
            && release_ms.is_finite()
            && release_ms >= 0.0)
        {
            return Err(PyValueError::new_err(
                "attack_ms and release_ms must be finite and not negative",
            ));
        }
        // A raw pointer is not `Send`; the exporter keeps the memory alive
        // while `buf` lives, which outlasts the closure.
        let ptr = buf.buf_ptr() as usize;
        let added = py.detach(|| {
            // SAFETY: `buf` is a C-contiguous, aligned (checked by
            // `PyBuffer::get`) f32 buffer of `len` items that stays exported
            // until `buf` drops after this closure.
            let samples = unsafe { std::slice::from_raw_parts(ptr as *const f32, len) };
            let table = TableSource::new(samples.into(), attack_ms, release_ms)
                .map_err(PyValueError::new_err)?;
            self.with(|engine| engine.add_source(Arc::new(table)))
        })?;
        drop(buf);
        added_id(added)
    }

    /// Register a mono buffer (1-D C-contiguous finite float32, not empty)
    /// made at `rate` Hz, played once or looped; the start rate is a pitch
    /// ratio. `release_ms = None`: a key up is ignored and the buffer rings
    /// out (not for a loop). Returns the source id.
    #[pyo3(signature = (samples, rate, r#loop, release_ms, voice))]
    fn add_pcm(
        &self,
        py: Python<'_>,
        samples: &Bound<'_, PyAny>,
        rate: f32,
        r#loop: bool,
        release_ms: Option<f32>,
        voice: u32,
    ) -> PyResult<u32> {
        if self.closed.load(Ordering::Acquire) {
            return Err(closed_error());
        }
        let buf = f32_buffer(samples, "samples")?;
        if buf.dimensions() != 1 || !buf.is_c_contiguous() {
            return Err(PyValueError::new_err("samples must be 1-D and C-contiguous"));
        }
        let data = buf.to_vec(py)?;
        let added = py.detach(|| {
            let source = PcmSource::new(data.into(), rate, r#loop, release_ms)
                .map_err(PyValueError::new_err)?;
            self.with(|engine| engine.add_voice_source(voice, Arc::new(source)))
        })?;
        added_id(added)
    }

    /// Add a synth pipe: `tables` float32 `(4, 2048)` C-contiguous, `statics`
    /// float32 `(23,)`, `block` the voice's live parameter block. The copy is
    /// made with the GIL released.
    #[cfg(feature = "synth")]
    #[pyo3(signature = (tables, statics, block, sample_rate, voice = None))]
    fn add_synth(
        &self,
        py: Python<'_>,
        tables: &Bound<'_, PyAny>,
        statics: &Bound<'_, PyAny>,
        block: usize,
        sample_rate: u32,
        voice: Option<u32>,
    ) -> PyResult<u32> {
        if self.closed.load(Ordering::Acquire) {
            return Err(closed_error());
        }
        if block >= MAX_PARAM_BLOCKS {
            return Err(PyValueError::new_err(format!(
                "block {block} out of range (0..{MAX_PARAM_BLOCKS})"
            )));
        }
        if sample_rate == 0 {
            return Err(PyValueError::new_err("sample_rate must be positive"));
        }
        let tb = f32_buffer(tables, "tables")?;
        let sb = f32_buffer(statics, "statics")?;
        if tb.dimensions() != 2
            || tb.shape() != [SYNTH_BANDS, SYNTH_TABLE_LEN]
            || !tb.is_c_contiguous()
        {
            return Err(PyValueError::new_err(format!(
                "tables must be C-contiguous with shape ({SYNTH_BANDS}, {SYNTH_TABLE_LEN})"
            )));
        }
        if sb.dimensions() != 1 || sb.item_count() != STATIC_LEN || !sb.is_c_contiguous() {
            return Err(PyValueError::new_err(format!(
                "statics must be 1-D with {STATIC_LEN} items"
            )));
        }
        let (tp, sp) = (tb.buf_ptr() as usize, sb.buf_ptr() as usize);
        let tlen = SYNTH_BANDS * SYNTH_TABLE_LEN;
        let added = py.detach(|| {
            // SAFETY: both buffers are C-contiguous, aligned f32 exports of
            // the checked lengths that stay alive until after this closure.
            let t = unsafe { std::slice::from_raw_parts(tp as *const f32, tlen) };
            let st = unsafe { std::slice::from_raw_parts(sp as *const f32, STATIC_LEN) };
            let mut fixed = [0.0f32; STATIC_LEN];
            fixed.copy_from_slice(st);
            let src = SynthSource::new(t.into(), fixed, block as u16, sample_rate as f32)
                .map_err(PyValueError::new_err)?;
            // Without a voice number the parameter block names the voice.
            let voice = voice.unwrap_or(block as u32);
            self.with(|engine| engine.add_voice_source(voice, Arc::new(src)))
        })?;
        drop(tb);
        drop(sb);
        added_id(added)
    }

    /// Load a sample source from file ranges (reading, conversion and the
    /// registration run with the GIL released). Returns
    /// `(source_id, bytes, locked, lock_error_code)`.
    #[cfg(feature = "sampler")]
    #[pyo3(signature = (spec, voice = 0))]
    fn add_sample(&self, py: Python<'_>, spec: SampleSpecIn, voice: u32)
        -> PyResult<(u32, usize, bool, u32)> {
        if self.closed.load(Ordering::Acquire) {
            return Err(closed_error());
        }
        py.detach(|| -> PyResult<(u32, usize, bool, u32)> {
            let storage = match spec.storage_bits {
                16 => Storage::I16,
                24 => Storage::I24,
                n => return Err(PyValueError::new_err(format!("storage_bits {n} must be 16 or 24"))),
            };
            let afmt = pcm(spec.attack_format);
            if afmt.channels == 0 {
                return Err(PyValueError::new_err("attack has zero channels"));
            }
            if spec.attack_end <= spec.attack_start {
                return Err(PyValueError::new_err("empty attack range"));
            }
            let loop_range = match (spec.loop_start, spec.loop_end) {
                (None, None) => None,
                (Some(ls), Some(le)) => {
                    if le <= ls || ls < spec.attack_start || le > spec.attack_end {
                        return Err(PyValueError::new_err("loop outside the attack range"));
                    }
                    Some(((ls - spec.attack_start) as usize, (le - spec.attack_start) as usize))
                }
                _ => return Err(PyValueError::new_err("loop_start and loop_end go together")),
            };
            let mut attack = read_interleaved(
                std::path::Path::new(&spec.attack_path), &afmt, spec.attack_start, spec.attack_end,
            ).map_err(sample_err)?;
            let a_ch = (afmt.channels as usize).min(2);
            let mut release = None;
            let mut r_ch = 0usize;
            if let Some(path) = &spec.release_path {
                let rf = spec
                    .release_format
                    .ok_or_else(|| PyValueError::new_err("release_format missing"))?;
                let rfmt = pcm(rf);
                if rfmt.channels == 0 {
                    return Err(PyValueError::new_err("release has zero channels"));
                }
                if spec.release_end > spec.release_start {
                    release = Some(
                        read_interleaved(std::path::Path::new(path), &rfmt, spec.release_start, spec.release_end)
                            .map_err(sample_err)?,
                    );
                    r_ch = (rfmt.channels as usize).min(2);
                }
            }
            // A short release that cannot be read is left out: the long one plays.
            let mut short = Vec::new();
            for s in &spec.short_releases {
                let fmt = pcm(s.format);
                if fmt.channels == 0 || s.end <= s.start {
                    continue;
                }
                if let Ok(data) = read_interleaved(std::path::Path::new(&s.path), &fmt, s.start, s.end) {
                    short.push((s, data, (fmt.channels as usize).min(2)));
                }
            }
            let channels = short.iter().fold(a_ch.max(r_ch), |m, &(_, _, c)| m.max(c));
            if a_ch != channels {
                attack = to_channels(&attack, a_ch, channels);
            }
            if let Some(r) = release.as_mut() {
                if r_ch != channels {
                    *r = to_channels(r, r_ch, channels);
                }
            }
            for (_, data, c) in &mut short {
                if *c != channels {
                    *data = to_channels(data, *c, channels);
                }
            }
            let short_parts: Vec<ShortPart> = short
                .iter()
                .map(|(s, data, _)| ShortPart {
                    max_hold_ms: s.max_hold_ms,
                    data: data.as_slice(),
                    rate_mul: s.rate_mul,
                    xfade_ms: s.xfade_ms,
                })
                .collect();
            if let Some((_, le)) = loop_range {
                if le > attack.len() / channels {
                    return Err(PyValueError::new_err("loop beyond the end of the file"));
                }
            }
            let end = spec.attack_start + (attack.len() / channels) as u64;
            let mut loops = Vec::with_capacity(spec.loops.len());
            for &(ls, le, xfade) in &spec.loops {
                if le <= ls || ls < spec.attack_start || le > end {
                    return Err(PyValueError::new_err("loop outside the attack range"));
                }
                loops.push(((ls - spec.attack_start) as usize, (le - spec.attack_start) as usize, xfade));
            }
            let (src, outcome) = build_sample(&SampleParts {
                channels,
                attack: &attack,
                loop_range,
                loop_xfade: spec.loop_xfade,
                loops: &loops,
                release: release.as_deref(),
                short: &short_parts,
                release_rate_mul: spec.release_rate_mul,
                release_xfade_ms: spec.release_xfade_ms,
                period: spec.period,
                storage,
                lock: spec.lock,
            })
            .map_err(sample_err)?;
            drop(attack);
            drop(release);
            drop(short_parts);
            drop(short);
            use crate::source::Source;
            let bytes = src.bytes();
            let (locked, code) = match outcome {
                LockOutcome::Locked => (true, 0),
                LockOutcome::NotLocked(c) => (false, c),
                LockOutcome::NotRequested => (false, 0),
            };
            let added = self.with(|e| e.add_voice_source(voice, Arc::new(src)))?;
            Ok((added_id(added)?, bytes, locked, code))
        })
    }

    /// Count sources shared by several voices for others of them:
    /// `[(source_id, voice), ...]`, all at once.
    fn set_source_voices(&self, moves: Vec<(u32, u32)>) -> PyResult<()> {
        let moves: Vec<_> = moves.into_iter().map(|(id, voice)| (SourceId(id), voice)).collect();
        self.with(|e| e.set_source_voices(&moves))?
            .map_err(|e| PyValueError::new_err(e.to_string()))
    }

    /// Fade out every instance of the source; the id may be reused afterwards.
    fn remove_source(&self, source_id: u32) -> PyResult<()> {
        self.with(|e| e.remove_source(SourceId(source_id)))
    }

    /// Start an instance under `handle` (non-zero; use a fresh one per start).
    /// `release_limit_ms` ends a recorded release early (0 = full).
    #[pyo3(signature = (handle, source_id, bus, rate, gain, pan = 0.0, release_limit_ms = 0.0, lfo = true))]
    #[allow(clippy::too_many_arguments)]
    fn start(
        &self,
        handle: u64,
        source_id: u32,
        bus: usize,
        rate: f64,
        gain: f32,
        pan: f32,
        release_limit_ms: f32,
        lfo: bool,
    ) -> PyResult<()> {
        if handle == 0 {
            return Err(PyValueError::new_err("handle 0 is reserved"));
        }
        if !(rate.is_finite() && gain.is_finite() && pan.is_finite()) {
            return Err(PyValueError::new_err("rate, gain and pan must be finite"));
        }
        check_release_limit(release_limit_ms)?;
        let bus = bus_index(bus)?;
        let params = StartParams { rate, gain, pan, release_limit_ms };
        self.with(|e| {
            if lfo {
                e.start(handle, SourceId(source_id), bus, params)
            } else {
                e.start_without_lfo(handle, SourceId(source_id), bus, params)
            }
        })
    }

    /// Move a sounding instance to a new pan (-1..1) over about 20 ms.
    fn set_pan(&self, handle: u64, pan: f32) -> PyResult<()> {
        if !pan.is_finite() {
            return Err(PyValueError::new_err("pan must be finite"));
        }
        self.with(|e| e.set_pan(handle, pan))
    }

    /// Change the release limit of a held instance (0 = full), heard at its
    /// key up; an instance already releasing keeps the limit it has.
    fn set_release_limit(&self, handle: u64, release_limit_ms: f32) -> PyResult<()> {
        check_release_limit(release_limit_ms)?;
        self.with(|e| e.set_release_limit(handle, release_limit_ms))
    }

    fn release(&self, handle: u64) -> PyResult<()> {
        self.with(|e| e.release(handle))
    }

    fn release_all(&self) -> PyResult<()> {
        self.with(|e| e.release_all())
    }

    fn set_master(&self, value: f32) -> PyResult<()> {
        self.with(|e| e.set_master(value))
    }

    /// Start or stop the analysis tap.
    fn set_tap(&self, on: bool) -> PyResult<()> {
        self.with(|e| e.set_tap(on))
    }

    /// Read tapped frames into `out`, a writable float32 buffer of shape
    /// `(frames, 4)` (dry, wet, left, right); returns how many were written.
    fn read_tap(&self, py: Python<'_>, out: &Bound<'_, PyAny>) -> PyResult<usize> {
        let buf = f32_buffer(out, "out")?;
        if buf.readonly() || !buf.is_c_contiguous() || buf.dimensions() != 2 || buf.shape()[1] != 4 {
            return Err(PyValueError::new_err(
                "out must be a writable C-contiguous array of shape (frames, 4)",
            ));
        }
        let len = buf.item_count();
        let ptr = buf.buf_ptr() as usize;
        let frames = py.detach(|| {
            self.with(|e| {
                // SAFETY: as in `render`: writable, contiguous, exported until
                // `buf` drops after this closure.
                let out = unsafe { std::slice::from_raw_parts_mut(ptr as *mut f32, len) };
                e.read_tap(out)
            })
        });
        drop(buf);
        frames
    }

    /// The treble shelf: centre in Hz and cut in dB (0 = off).
    fn set_treble(&self, hz: f32, cut_db: f32) -> PyResult<()> {
        self.with(|e| e.set_treble(hz, cut_db))
    }

    /// Reverb impulse: two 1-D C-contiguous float32 buffers (pass the same one
    /// for a mono impulse). The convolver is built with the GIL released.
    fn set_reverb(
        &self,
        py: Python<'_>,
        left: &Bound<'_, PyAny>,
        right: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        let mut channels: Vec<Vec<f32>> = Vec::with_capacity(2);
        for (obj, what) in [(left, "left"), (right, "right")] {
            let buf = f32_buffer(obj, what)?;
            if buf.dimensions() != 1 || !buf.is_c_contiguous() {
                return Err(PyValueError::new_err(format!(
                    "{what} must be 1-D and C-contiguous"
                )));
            }
            let (ptr, len) = (buf.buf_ptr() as usize, buf.item_count());
            // SAFETY: a C-contiguous, aligned f32 export of `len` items that
            // stays valid until `buf` drops at the end of this iteration.
            let samples = unsafe { std::slice::from_raw_parts(ptr as *const f32, len) };
            channels.push(samples.to_vec());
        }
        py.detach(|| self.with(|e| e.set_reverb(&channels[0], &channels[1])))
    }

    fn clear_reverb(&self) -> PyResult<()> {
        self.with(|e| e.clear_reverb())
    }

    /// Stereo width of the reverb signal (0..=2, 1 = unchanged).
    fn set_reverb_width(&self, width: f32) -> PyResult<()> {
        self.with(|e| e.set_reverb_width(width))
    }

    /// Dry and room gains (linear, each 0..=1.5).
    fn set_mix(&self, dry: f32, room: f32) -> PyResult<()> {
        self.with(|e| e.set_mix(dry, room))
    }

    fn set_max_polyphony(&self, n: u32) -> PyResult<()> {
        self.with(|e| e.set_max_polyphony(n))
    }

    fn set_sample_rate(&self, rate: u32) -> PyResult<()> {
        self.with(|e| e.set_sample_rate(rate))
    }

    fn set_bus_param(&self, bus: usize, param: u32, value: f32) -> PyResult<()> {
        let bus = bus_index(bus)?;
        let param = BusParam::from_index(param)
            .ok_or_else(|| PyValueError::new_err(format!("unknown bus parameter {param}")))?;
        self.with(|e| e.set_bus_param(bus, param, value))
    }

    /// Live parameter block of a voice: float32 buffer of at most
    /// `PARAM_BLOCK_LEN` values; `glide` moves there over about 20 ms.
    #[pyo3(signature = (block, values, glide = true))]
    fn set_param_block(&self, block: usize, values: &Bound<'_, PyAny>, glide: bool) -> PyResult<()> {
        if block >= MAX_PARAM_BLOCKS {
            return Err(PyValueError::new_err(format!(
                "block {block} out of range (0..{MAX_PARAM_BLOCKS})"
            )));
        }
        let buf = f32_buffer(values, "values")?;
        if buf.dimensions() != 1 || buf.item_count() > PARAM_BLOCK_LEN {
            return Err(PyValueError::new_err(format!(
                "values must be 1-D with at most {PARAM_BLOCK_LEN} items"
            )));
        }
        let v = buf.to_vec(values.py())?;
        self.with(|e| e.set_param_block(block as u16, &v, glide))
    }

    /// Push waiting commands into the ring and drop collected sources; call it
    /// regularly, since the backlog only moves on control calls.
    fn flush(&self, py: Python<'_>) -> PyResult<()> {
        py.detach(|| self.with(|e| e.flush()))
    }

    /// Render into `out`: a writable C-contiguous float32 buffer of shape
    /// `(frames, 1 | 2)`, with the GIL released. After a panic inside the
    /// engine it writes silence (see `poisoned`).
    fn render(&self, py: Python<'_>, out: &Bound<'_, PyAny>) -> PyResult<()> {
        if self.closed.load(Ordering::Acquire) {
            return Err(closed_error());
        }
        let buf = f32_buffer(out, "out")?;
        if buf.readonly() {
            return Err(PyValueError::new_err("out is read-only"));
        }
        if !buf.is_c_contiguous() {
            return Err(PyValueError::new_err("out must be C-contiguous"));
        }
        if buf.dimensions() != 2 || !matches!(buf.shape()[1], 1 | 2) {
            return Err(PyValueError::new_err(
                "out must have shape (frames, 1) or (frames, 2)",
            ));
        }
        let channels = buf.shape()[1];
        let len = buf.item_count();
        let ptr = buf.buf_ptr() as usize;
        py.detach(|| {
            self.with(|engine| {
                if len == 0 {
                    return;
                }
                // SAFETY: `buf` is a writable, C-contiguous, aligned f32
                // buffer of `len` items, exported until `buf` drops after
                // this closure. Python code on another thread could touch it
                // meanwhile, as with any buffer handed to native code.
                let out = unsafe { std::slice::from_raw_parts_mut(ptr as *mut f32, len) };
                if self.poisoned.load(Ordering::Acquire) {
                    out.fill(0.0);
                    return;
                }
                // The default panic hook still reports the panic on stderr,
                // from whichever thread (a render worker) it happened on.
                let rendered =
                    panic::catch_unwind(AssertUnwindSafe(|| engine.render(out, channels)));
                if rendered.is_err() {
                    self.poisoned.store(true, Ordering::Release);
                    out.fill(0.0);
                }
            })
        })?;
        drop(buf);
        Ok(())
    }

    /// Counters; reading resets `render_ns_max`.
    fn stats(&self) -> PyResult<PyEngineStats> {
        self.with(|e| e.stats().into())
    }

    /// True after a render panicked; renders are silent from then on.
    #[getter]
    fn poisoned(&self) -> bool {
        self.poisoned.load(Ordering::Acquire)
    }

    /// Stop and join the render workers and free the engine. Idempotent;
    /// later calls raise `RuntimeError("engine closed")`. The audio thread
    /// must have stopped calling `render` first.
    fn close(&self, py: Python<'_>) {
        self.closed.store(true, Ordering::Release);
        py.detach(|| {
            let engine = self
                .engine
                .write()
                .unwrap_or_else(|e| e.into_inner())
                .take();
            drop(engine);
        });
    }
}

#[cfg(feature = "sampler")]
/// Bytes of sample memory currently locked in RAM.
#[pyfunction(name = "locked_bytes")]
fn py_locked_bytes() -> u64 {
    locked_bytes()
}

#[cfg(feature = "sampler")]
/// Test hook: make every lock request fail with `code` (None = off).
#[pyfunction(name = "_force_lock_failure")]
fn py_force_lock_failure(code: Option<u32>) {
    force_lock_failure(code)
}

#[pymodule]
fn organ_engine(module: &Bound<'_, PyModule>) -> PyResult<()> {
    #[cfg(feature = "sampler")]
    {
        module.add("SAMPLE_STORAGE_BITS", (16u32, 24u32))?;
        module.add_function(wrap_pyfunction!(py_locked_bytes, module)?)?;
        module.add_function(wrap_pyfunction!(py_force_lock_failure, module)?)?;
    }
    module.add("MAX_VOICES", MAX_VOICES)?;
    module.add("HAS_SYNTH", cfg!(feature = "synth"))?;
    module.add("HAS_SAMPLER", cfg!(feature = "sampler"))?;
    module.add("API_VERSION", API_VERSION)?;
    module.add("SOURCE_HASH", env!("ORGAN_ENGINE_SOURCE_HASH"))?;
    module.add("MAX_POLYPHONY", MAX_POLYPHONY)?;
    module.add("SLOT_CAPACITY", SLOT_CAPACITY)?;
    module.add("MAX_SOURCES", MAX_SOURCES)?;
    module.add("MAX_BUSES", MAX_BUSES)?;
    module.add("PARAM_BLOCK_LEN", PARAM_BLOCK_LEN)?;
    #[cfg(feature = "synth")]
    {
        module.add("SYNTH_BANDS", SYNTH_BANDS)?;
        module.add("SYNTH_TABLE_LEN", SYNTH_TABLE_LEN)?;
        module.add("SYNTH_STATIC_LEN", STATIC_LEN)?;
        module.add("SYNTH_LIVE_LEN", LIVE_LEN)?;
    }
    module.add("MAX_PARAM_BLOCKS", MAX_PARAM_BLOCKS)?;
    module.add("BUS_GAIN", BusParam::Gain as u32)?;
    module.add("BUS_SWELL_GAIN", BusParam::SwellGain as u32)?;
    module.add("BUS_SWELL_CUTOFF", BusParam::SwellCutoff as u32)?;
    module.add("BUS_SWELL_WET", BusParam::SwellWet as u32)?;
    module.add("BUS_TREMOLO_ON", BusParam::TremoloOn as u32)?;
    module.add("BUS_TREMOLO_RATE", BusParam::TremoloRate as u32)?;
    module.add("BUS_TREMOLO_PITCH", BusParam::TremoloPitch as u32)?;
    module.add("BUS_TREMOLO_AMP", BusParam::TremoloAmp as u32)?;
    module.add("BUS_TREMOLO_TONE", BusParam::TremoloTone as u32)?;
    module.add("BUS_LOW_SHELF", BusParam::LowShelf as u32)?;
    module.add("BUS_HIGH_SHELF", BusParam::HighShelf as u32)?;
    module.add("BUS_DELAY", BusParam::Delay as u32)?;
    module.add("BUS_SEND", BusParam::Send as u32)?;
    module.add_class::<PyEngine>()?;
    module.add_class::<PyEngineStats>()?;
    Ok(())
}
