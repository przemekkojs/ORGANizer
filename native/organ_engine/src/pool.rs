//! Fixed pool of render worker threads, woken once per block.
//!
//! No mutex and no condvar: an `AtomicU64` epoch announces a job, an
//! `AtomicUsize` counts the workers that have finished it. A worker spins on
//! the epoch for up to `SPIN` and then parks. `run` (the audio thread) bumps
//! the epoch, unparks the workers that went to sleep, does its own share as
//! participant 0, and spins until every worker has reported. Nothing here
//! allocates, frees or blocks after `new`.
//!
//! # Wake-up protocol (why no wake-up is lost)
//!
//! Worker, before parking:          Audio thread, in `run`:
//!   W1 `sleeping = true`  (SeqCst)    A1 `epoch += 1`             (SeqCst)
//!   W2 `epoch == seen?`   (SeqCst)    A2 `sleeping?` (SeqCst) -> `unpark`
//!   W3 `park()` if so
//!
//! All four are SeqCst, so they sit in one total order. If A2 comes before W1
//! it reads `false`, but then A1 (before A2) also comes before W2, so W2 sees
//! the new epoch and the worker does not park. Otherwise A2 sees `true` and
//! unparks. `unpark` before `park` leaves a token that makes the next `park`
//! return at once, so the gap between W2 and W3 is harmless. Spurious wake-ups
//! (and stale tokens) only send the worker round its loop again: it re-checks
//! the epoch, spins and parks again.
//!
//! # What the atomics order
//!
//! Everything the audio thread writes before A1 (the job pointer, whatever
//! the job reads) happens-before a worker's Acquire/SeqCst load that sees the
//! new epoch. Everything a worker writes before its Release `done += 1`
//! happens-before the audio thread's Acquire load that reads the final count
//! (each increment heads a release sequence that the later increments
//! continue). So the job's effects are visible when `run` returns, and the job
//! pointer is no longer read by anyone when `run` clears it.

use std::cell::UnsafeCell;
use std::hint::spin_loop;
use std::panic::{self, AssertUnwindSafe};
use std::sync::atomic::{AtomicBool, AtomicU64, AtomicUsize, Ordering};
use std::sync::Arc;
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

use crate::denormal::FtzGuard;

/// How long an idle worker spins on the epoch before it parks.
pub const SPIN: Duration = Duration::from_micros(50);

/// Spin iterations between two reads of the clock.
const SPINS_PER_CLOCK_READ: u32 = 64;

/// A job with the lifetime of its borrow erased; valid only inside `run`.
type JobPtr = *const (dyn Fn(usize) + Sync + 'static);

/// Keeps hot atomics on their own cache lines.
#[repr(align(128))]
struct Padded<T>(T);

struct Shared {
    /// Bumped once per `run`; a worker runs the job when it sees a new value.
    epoch: Padded<AtomicU64>,
    /// Workers that finished the current job.
    done: Padded<AtomicUsize>,
    /// Per worker (index - 1): about to park, or parked.
    sleeping: Box<[Padded<AtomicBool>]>,
    /// Written only by `run` (see the module notes for the ordering).
    job: UnsafeCell<Option<JobPtr>>,
    stop: AtomicBool,
    /// A worker's job panicked in the current `run`.
    panicked: AtomicBool,
    /// Workers past their start-up.
    ready: AtomicUsize,
}

// SAFETY: everything but `job` is atomic. `job` is written only by `run`
// (which holds `&mut WorkerPool`, so there is one writer): before the epoch
// is published and after every worker has reported `done`. Workers read it
// only between seeing the new epoch and reporting `done`, so the module
// notes' happens-before edges separate every write from every read. The
// pointee is `Sync`, so calling it from several threads at once is allowed.
unsafe impl Sync for Shared {}
// SAFETY: the raw job pointer is the only non-`Send` part; see above.
unsafe impl Send for Shared {}

/// Fixed render threads. `run` hands every participant (the caller as 0, the
/// workers as 1..=workers) the same job and returns when all have finished.
pub struct WorkerPool {
    shared: Arc<Shared>,
    /// Worker `i + 1`.
    handles: Vec<JoinHandle<()>>,
}

impl WorkerPool {
    /// Starts `workers` threads (fewer if the OS refuses one) and waits until
    /// they are set up, so their start-up never overlaps a `run`.
    pub fn new(workers: usize) -> WorkerPool {
        let shared = Arc::new(Shared {
            epoch: Padded(AtomicU64::new(0)),
            done: Padded(AtomicUsize::new(0)),
            sleeping: (0..workers)
                .map(|_| Padded(AtomicBool::new(false)))
                .collect(),
            job: UnsafeCell::new(None),
            stop: AtomicBool::new(false),
            panicked: AtomicBool::new(false),
            ready: AtomicUsize::new(0),
        });
        let mut handles = Vec::with_capacity(workers);
        for index in 1..=workers {
            let s = Arc::clone(&shared);
            let spawned = thread::Builder::new()
                .name(format!("organ-render-{index}"))
                .spawn(move || worker_main(&s, index));
            match spawned {
                Ok(handle) => handles.push(handle),
                // Indices stay contiguous: `run` waits for exactly these.
                Err(_) => break,
            }
        }
        while shared.ready.load(Ordering::Acquire) < handles.len() {
            thread::yield_now();
        }
        WorkerPool { shared, handles }
    }

    /// Worker threads (participants minus the caller).
    pub fn workers(&self) -> usize {
        self.handles.len()
    }

    /// Run `job(i)` once for every participant: `0` on the calling thread,
    /// `1..=workers()` on the workers. Returns when all have finished. A panic
    /// in the caller's share is resumed, and a panic in a worker's share is
    /// raised here, only after every worker has finished.
    pub fn run(&mut self, job: &(dyn Fn(usize) + Sync)) {
        let workers = self.handles.len();
        if workers == 0 {
            job(0);
            return;
        }
        let shared = &*self.shared;
        // SAFETY: only the lifetime is erased (same fat-pointer layout). The
        // pointer is read by workers only until they report `done`, and this
        // function does not return (or unwind) before all have, so it never
        // outlives `job`.
        let ptr: JobPtr =
            unsafe { std::mem::transmute::<*const (dyn Fn(usize) + Sync + '_), JobPtr>(job) };
        // SAFETY: no worker reads `job` now: each reported `done` for the
        // previous epoch (or there was none) and waits for the next one.
        unsafe { *shared.job.get() = Some(ptr) };
        // Every worker finished the previous run, so nobody touches `done`.
        shared.done.0.store(0, Ordering::Relaxed);
        // Publishes `job`, `done` and the job's input (Release, and SeqCst
        // for the wake-up protocol, A1).
        shared.epoch.0.fetch_add(1, Ordering::SeqCst);
        for (handle, sleeping) in self.handles.iter().zip(shared.sleeping.iter()) {
            // A2. `unpark` neither allocates nor blocks.
            if sleeping.0.load(Ordering::SeqCst) {
                handle.thread().unpark();
            }
        }
        // `job` must stay alive until the workers are done, so a panic in
        // our share waits for them before it unwinds.
        let own = panic::catch_unwind(AssertUnwindSafe(|| job(0)));
        while shared.done.0.load(Ordering::Acquire) != workers {
            spin_loop();
        }
        // SAFETY: every worker has reported `done`, so none reads `job`.
        unsafe { *shared.job.get() = None };
        if let Err(payload) = own {
            panic::resume_unwind(payload);
        }
        if shared.panicked.swap(false, Ordering::Relaxed) {
            panic!("a render worker panicked");
        }
    }
}

impl Drop for WorkerPool {
    /// Stops and joins the workers. `run` borrows the pool mutably, so no
    /// job is in flight here.
    fn drop(&mut self) {
        self.shared.stop.store(true, Ordering::SeqCst);
        for handle in &self.handles {
            // Unconditional: a worker that parks after this finds the token.
            handle.thread().unpark();
        }
        for handle in self.handles.drain(..) {
            // A worker never unwinds (jobs run under `catch_unwind`).
            let _ = handle.join();
        }
    }
}

fn worker_main(shared: &Shared, index: usize) {
    let _priority = raise_priority();
    let _ftz = FtzGuard::new();
    let sleeping = &shared.sleeping[index - 1].0;
    shared.ready.fetch_add(1, Ordering::Release);
    let mut seen = 0;
    while let Some(epoch) = wait_for_epoch(shared, sleeping, seen) {
        seen = epoch;
        // SAFETY: `run` stored the pointer before publishing `epoch` (we
        // acquired it) and keeps the job alive until we report `done` below.
        if let Some(job) = unsafe { *shared.job.get() } {
            // SAFETY: as above; the job is `Sync`, so sharing it is fine.
            let job = unsafe { &*job };
            if let Err(payload) = panic::catch_unwind(AssertUnwindSafe(|| job(index))) {
                shared.panicked.store(true, Ordering::Relaxed);
                drop_payload(payload);
            }
        }
        // Always reported, also after a panic: `run` spins until it is.
        shared.done.0.fetch_add(1, Ordering::Release);
    }
}

/// The next epoch after `seen`, or `None` when the pool stops.
fn wait_for_epoch(shared: &Shared, sleeping: &AtomicBool, seen: u64) -> Option<u64> {
    loop {
        let started = Instant::now();
        let mut spins = 0u32;
        loop {
            let epoch = shared.epoch.0.load(Ordering::Acquire);
            if epoch != seen {
                return Some(epoch);
            }
            if shared.stop.load(Ordering::Relaxed) {
                return None;
            }
            spin_loop();
            spins = spins.wrapping_add(1);
            if spins % SPINS_PER_CLOCK_READ == 0 && started.elapsed() >= SPIN {
                break;
            }
        }
        // W1, W2 (module notes). `stop` needs no such care: `Drop` unparks
        // every worker after setting it.
        sleeping.store(true, Ordering::SeqCst);
        if shared.epoch.0.load(Ordering::SeqCst) == seen && !shared.stop.load(Ordering::SeqCst) {
            // W3; may return spuriously, which the loop absorbs.
            thread::park();
        }
        sleeping.store(false, Ordering::Relaxed);
    }
}

/// Dropping a panic payload can itself panic; that must not kill the worker
/// (`run` would wait for it forever), so such a payload is leaked.
fn drop_payload(payload: Box<dyn std::any::Any + Send>) {
    if let Err(inner) = panic::catch_unwind(AssertUnwindSafe(move || drop(payload))) {
        std::mem::forget(inner);
    }
}

/// MMCSS "Pro Audio" for the calling thread, reverted on drop; if MMCSS is
/// unavailable, time-critical priority instead. Failures are ignored.
#[cfg(windows)]
struct Priority(windows_sys::Win32::Foundation::HANDLE);

#[cfg(windows)]
impl Drop for Priority {
    fn drop(&mut self) {
        if !self.0.is_null() {
            // SAFETY: a handle returned by AvSetMmThreadCharacteristicsW on
            // this thread (the guard is dropped where it was made).
            unsafe {
                windows_sys::Win32::System::Threading::AvRevertMmThreadCharacteristics(self.0)
            };
        }
    }
}

#[cfg(windows)]
fn raise_priority() -> Priority {
    use windows_sys::Win32::System::Threading::{
        AvSetMmThreadCharacteristicsW, GetCurrentThread, SetThreadPriority,
        THREAD_PRIORITY_TIME_CRITICAL,
    };
    const fn wide<const N: usize>(s: &str) -> [u16; N] {
        let bytes = s.as_bytes();
        let mut out = [0u16; N];
        let mut i = 0;
        while i < bytes.len() {
            out[i] = bytes[i] as u16;
            i += 1;
        }
        out
    }
    const PRO_AUDIO: [u16; 10] = wide("Pro Audio");
    let mut task_index = 0u32;
    // SAFETY: a NUL-terminated UTF-16 task name and a valid out pointer, both
    // alive for the call.
    let handle = unsafe { AvSetMmThreadCharacteristicsW(PRO_AUDIO.as_ptr(), &mut task_index) };
    if handle.is_null() {
        // SAFETY: the pseudo-handle of the calling thread; no pointers.
        unsafe { SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_TIME_CRITICAL) };
    }
    Priority(handle)
}

#[cfg(not(windows))]
struct Priority;

#[cfg(not(windows))]
fn raise_priority() -> Priority {
    Priority
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::AtomicU32;

    /// Generous: every test finishes in well under a second.
    const LIMIT: Duration = Duration::from_secs(30);

    /// Aborts the test process if `f` does not finish within `limit`, so a
    /// lost wake-up fails loudly instead of hanging the run.
    fn with_watchdog<T>(limit: Duration, f: impl FnOnce() -> T) -> T {
        let finished = Arc::new(AtomicBool::new(false));
        let flag = Arc::clone(&finished);
        let dog = thread::spawn(move || {
            let started = Instant::now();
            while !flag.load(Ordering::Acquire) {
                if started.elapsed() > limit {
                    eprintln!("watchdog: the pool did not finish within {limit:?}");
                    std::process::abort();
                }
                thread::sleep(Duration::from_millis(5));
            }
        });
        let out = f();
        finished.store(true, Ordering::Release);
        dog.join().unwrap();
        out
    }

    #[test]
    fn run_calls_every_participant_once_and_waits_for_all() {
        with_watchdog(LIMIT, || {
            let mut pool = WorkerPool::new(3);
            assert_eq!(pool.workers(), 3);
            let calls: Vec<AtomicU32> = (0..4).map(|_| AtomicU32::new(0)).collect();
            pool.run(&|i| {
                // Workers finish well after the caller's share.
                if i != 0 {
                    thread::sleep(Duration::from_millis(20));
                }
                calls[i].fetch_add(1, Ordering::Relaxed);
            });
            let seen: Vec<u32> = calls.iter().map(|c| c.load(Ordering::Relaxed)).collect();
            assert_eq!(seen, vec![1, 1, 1, 1]);
        });
    }

    #[test]
    fn zero_workers_runs_on_the_caller_only() {
        let mut pool = WorkerPool::new(0);
        assert_eq!(pool.workers(), 0);
        let caller = thread::current().id();
        let calls = AtomicU32::new(0);
        pool.run(&|i| {
            assert_eq!(i, 0);
            assert_eq!(thread::current().id(), caller);
            calls.fetch_add(1, Ordering::Relaxed);
        });
        assert_eq!(calls.load(Ordering::Relaxed), 1);
    }

    #[test]
    fn workers_run_on_their_own_threads() {
        with_watchdog(LIMIT, || {
            let mut pool = WorkerPool::new(2);
            let ids: Vec<std::sync::Mutex<Option<thread::ThreadId>>> =
                (0..3).map(|_| std::sync::Mutex::new(None)).collect();
            pool.run(&|i| *ids[i].lock().unwrap() = Some(thread::current().id()));
            let ids: Vec<_> = ids
                .into_iter()
                .map(|m| m.into_inner().unwrap().unwrap())
                .collect();
            assert_eq!(ids[0], thread::current().id());
            assert!(ids[0] != ids[1] && ids[1] != ids[2] && ids[0] != ids[2]);
        });
    }

    #[test]
    fn many_runs_never_lose_a_wake_up() {
        // Mixes back-to-back runs (workers still spinning) with pauses longer
        // than SPIN (workers parked) and pauses near SPIN (the next epoch
        // racing a worker that is about to park).
        with_watchdog(LIMIT, || {
            let mut pool = WorkerPool::new(4);
            let total = AtomicU64::new(0);
            let pauses = [0u64, 0, 30, 45, 50, 55, 70, 200];
            for round in 0..6000u64 {
                pool.run(&|i| {
                    total.fetch_add(i as u64 + 1, Ordering::Relaxed);
                });
                let pause = pauses[(round % pauses.len() as u64) as usize];
                let until = Instant::now() + Duration::from_micros(pause);
                while Instant::now() < until {
                    spin_loop();
                }
            }
            // Each run adds 1 + 2 + 3 + 4 + 5.
            assert_eq!(total.load(Ordering::Relaxed), 6000 * 15);
        });
    }

    struct SharedSlice(*mut u64);
    // SAFETY: test helper; participants write disjoint ranges.
    unsafe impl Sync for SharedSlice {}
    impl SharedSlice {
        fn ptr(&self) -> *mut u64 {
            self.0
        }
    }

    #[test]
    fn job_effects_are_visible_after_run() {
        with_watchdog(LIMIT, || {
            let mut pool = WorkerPool::new(3);
            let mut data = vec![0u64; 4 * 1000];
            for round in 1..=200u64 {
                let base = SharedSlice(data.as_mut_ptr());
                let base = &base;
                pool.run(&move |i| {
                    // SAFETY: participant i writes only its own 1000 elements.
                    let mine =
                        unsafe { std::slice::from_raw_parts_mut(base.ptr().add(i * 1000), 1000) };
                    for x in mine {
                        *x = round * 10 + i as u64;
                    }
                });
                for (i, chunk) in data.chunks(1000).enumerate() {
                    assert!(chunk.iter().all(|&x| x == round * 10 + i as u64));
                }
            }
        });
    }

    #[test]
    fn worker_panic_is_raised_by_run_after_all_finished_and_the_pool_survives() {
        with_watchdog(LIMIT, || {
            let mut pool = WorkerPool::new(3);
            let finished = AtomicU32::new(0);
            let result = panic::catch_unwind(AssertUnwindSafe(|| {
                pool.run(&|i| {
                    if i == 2 {
                        panic!("test panic in worker 2");
                    }
                    thread::sleep(Duration::from_millis(10));
                    finished.fetch_add(1, Ordering::Relaxed);
                })
            }));
            assert!(result.is_err());
            assert_eq!(
                finished.load(Ordering::Relaxed),
                3,
                "the others completed first"
            );
            // Still usable, and the panic does not stick.
            let calls = AtomicU32::new(0);
            pool.run(&|_| {
                calls.fetch_add(1, Ordering::Relaxed);
            });
            assert_eq!(calls.load(Ordering::Relaxed), 4);
        });
    }

    #[test]
    fn caller_panic_waits_for_the_workers() {
        with_watchdog(LIMIT, || {
            let mut pool = WorkerPool::new(3);
            let finished = AtomicU32::new(0);
            let result = panic::catch_unwind(AssertUnwindSafe(|| {
                pool.run(&|i| {
                    if i == 0 {
                        panic!("test panic on the caller");
                    }
                    thread::sleep(Duration::from_millis(20));
                    finished.fetch_add(1, Ordering::Relaxed);
                })
            }));
            assert!(result.is_err());
            assert_eq!(finished.load(Ordering::Relaxed), 3);
            let calls = AtomicU32::new(0);
            pool.run(&|_| {
                calls.fetch_add(1, Ordering::Relaxed);
            });
            assert_eq!(calls.load(Ordering::Relaxed), 4);
        });
    }

    #[test]
    fn drop_joins_spinning_and_parked_workers() {
        with_watchdog(LIMIT, || {
            // Dropped while spinning (right after a run) ...
            let mut pool = WorkerPool::new(4);
            pool.run(&|_| {});
            drop(pool);
            // ... and while parked.
            let mut pool = WorkerPool::new(4);
            pool.run(&|_| {});
            let asleep = |pool: &WorkerPool| {
                pool.shared
                    .sleeping
                    .iter()
                    .all(|s| s.0.load(Ordering::SeqCst))
            };
            let started = Instant::now();
            while !asleep(&pool) {
                assert!(started.elapsed() < Duration::from_secs(5), "workers park");
                thread::sleep(Duration::from_millis(1));
            }
            let shared = Arc::clone(&pool.shared);
            drop(pool);
            // Every worker has exited and released its `Arc`.
            assert_eq!(Arc::strong_count(&shared), 1);
        });
    }

    #[test]
    fn workers_have_flush_to_zero() {
        with_watchdog(LIMIT, || {
            let mut pool = WorkerPool::new(2);
            let flushed: Vec<AtomicBool> = (0..3).map(|_| AtomicBool::new(false)).collect();
            pool.run(&|i| {
                let product = std::hint::black_box(1e-38f32) * std::hint::black_box(1e-3f32);
                flushed[i].store(product == 0.0, Ordering::Relaxed);
            });
            if cfg!(target_arch = "x86_64") {
                assert!(flushed[1].load(Ordering::Relaxed) && flushed[2].load(Ordering::Relaxed));
            }
        });
    }
}
