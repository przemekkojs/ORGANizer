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
use pyo3::exceptions::{PyRuntimeError, PyValueError};
use pyo3::prelude::*;

use crate::bus::BusParam;
use crate::engine::{Engine, EngineConfig, EngineError};
use crate::params::{MAX_PARAM_BLOCKS, PARAM_BLOCK_LEN};
use crate::source::{SourceId, StartParams};
use crate::stats::StatsSnapshot;
use crate::synth::{SynthSource, STATIC_LEN, LIVE_LEN, SYNTH_BANDS, SYNTH_TABLE_LEN};
use crate::table::TableSource;
use crate::{MAX_BUSES, MAX_POLYPHONY, MAX_SOURCES, SLOT_CAPACITY};

/// Bumped on every incompatible change; `sound/native.py` checks it.
const API_VERSION: u32 = 4;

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
        match added {
            Ok(SourceId(id)) => Ok(id),
            Err(EngineError::TooManySources) => Err(PyRuntimeError::new_err("too many sources")),
        }
    }

    /// Add a synth pipe: `tables` float32 `(4, 2048)` C-contiguous, `statics`
    /// float32 `(23,)`, `block` the voice's live parameter block. The copy is
    /// made with the GIL released.
    fn add_synth(
        &self,
        py: Python<'_>,
        tables: &Bound<'_, PyAny>,
        statics: &Bound<'_, PyAny>,
        block: usize,
        sample_rate: u32,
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
            self.with(|engine| engine.add_source(Arc::new(src)))
        })?;
        drop(tb);
        drop(sb);
        match added {
            Ok(SourceId(id)) => Ok(id),
            Err(EngineError::TooManySources) => Err(PyRuntimeError::new_err("too many sources")),
        }
    }

    /// Fade out every instance of the source; the id may be reused afterwards.
    fn remove_source(&self, source_id: u32) -> PyResult<()> {
        self.with(|e| e.remove_source(SourceId(source_id)))
    }

    /// Start an instance under `handle` (non-zero; use a fresh one per start).
    #[pyo3(signature = (handle, source_id, bus, rate, gain, pan = 0.0))]
    fn start(
        &self,
        handle: u64,
        source_id: u32,
        bus: usize,
        rate: f64,
        gain: f32,
        pan: f32,
    ) -> PyResult<()> {
        if handle == 0 {
            return Err(PyValueError::new_err("handle 0 is reserved"));
        }
        if !(rate.is_finite() && gain.is_finite() && pan.is_finite()) {
            return Err(PyValueError::new_err("rate, gain and pan must be finite"));
        }
        let bus = bus_index(bus)?;
        self.with(|e| {
            e.start(
                handle,
                SourceId(source_id),
                bus,
                StartParams { rate, gain, pan },
            )
        })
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

#[pymodule]
fn organ_engine(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add("API_VERSION", API_VERSION)?;
    module.add("SOURCE_HASH", env!("ORGAN_ENGINE_SOURCE_HASH"))?;
    module.add("MAX_POLYPHONY", MAX_POLYPHONY)?;
    module.add("SLOT_CAPACITY", SLOT_CAPACITY)?;
    module.add("MAX_SOURCES", MAX_SOURCES)?;
    module.add("MAX_BUSES", MAX_BUSES)?;
    module.add("PARAM_BLOCK_LEN", PARAM_BLOCK_LEN)?;
    module.add("SYNTH_BANDS", SYNTH_BANDS)?;
    module.add("SYNTH_TABLE_LEN", SYNTH_TABLE_LEN)?;
    module.add("SYNTH_STATIC_LEN", STATIC_LEN)?;
    module.add("SYNTH_LIVE_LEN", LIVE_LEN)?;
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
    module.add_class::<PyEngine>()?;
    module.add_class::<PyEngineStats>()?;
    Ok(())
}
