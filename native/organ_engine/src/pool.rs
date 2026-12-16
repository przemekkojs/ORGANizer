//! Fixed pool of render worker threads, woken once per block.
//!
//! No mutex and no condvar: an `AtomicU64` epoch announces a job, a gate word
//! admits the workers that arrive while the caller is still working, and an
//! `AtomicUsize` counts the admitted workers that have finished. A worker
//! spins on the epoch for up to `SPIN` and then parks. `run` (the audio
//! thread) opens the gate, bumps the epoch, unparks the workers that went to
//! sleep, does its own share as participant 0, closes the gate and waits only
//! for the workers that got in. A worker that wakes late finds the gate
//! closed and goes back to waiting without touching the job, so `run` never
//! waits for a wake-up. Jobs must therefore share their work dynamically: the
//! caller's `job(0)` has to be able to do all of it. Nothing here allocates,
//! frees or blocks after `new`.
//!
//! # Wake-up protocol (why no wake-up is lost)
//!
//! Worker, before parking:          Audio thread, in `run`:
//!   W1 `sleeping = true`  (SeqCst)    A1 `epoch = e`              (SeqCst)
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
//! # Entry gate (why no worker touches a finished job)
//!
//! The gate word is `tag(e) | CLOSED? | entered`. Before A1, `run` stores
//! `tag(e)` (open, 0 entered). A worker that has seen epoch `e` enters with a
//! CAS from `tag(e) | n` to `tag(e) | n + 1`; it fails, and the worker skips
//! epoch `e`, when the word carries `CLOSED` or another epoch's tag. After
//! its own share `run` does `fetch_or(CLOSED)`, which returns the number of
//! workers that got in. All updates of the gate are read-modify-writes or
//! the caller's store, in one modification order: each successful entry CAS
//! comes before the close (it is counted) and each CAS after the close fails.
//! So exactly the counted workers read the job pointer, each only after its
//! CAS and before its `done += 1`, and `run` waits until `done` reaches that
//! count. A worker held up after seeing `e` compares against `tag(e)`, so it
//! cannot enter a later run either (the tag holds 47 bits of the epoch; a
//! worker would have to stall for 2^47 runs). Nothing waits for a worker to
//! get in, so when none does, `job(0)` alone does all the work.
//!
//! # What the atomics order
//!
//! Everything the audio thread writes before A1 (the job pointer, the gate,
//! whatever the job reads) happens-before a worker's Acquire/SeqCst load that
//! sees the new epoch, and a worker reads the job only after that load and
//! its entry CAS. Everything an admitted worker writes before its Release
//! `done += 1` happens-before the audio thread's Acquire load that reads the
//! final count (each increment heads a release sequence that the later
//! increments continue). So the job's effects are visible when `run`
//! returns, and the job pointer is no longer read by anyone when `run`
//! clears it.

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

/// How long `run` spins on unfinished workers before it yields its CPU on
/// every pass (a worker that can only run on the caller's CPU must get it).
pub const CALLER_SPIN: Duration = Duration::from_micros(20);

/// Spin iterations between two reads of the clock.
const SPINS_PER_CLOCK_READ: u32 = 64;

/// Gate word: low bits count the workers that entered, then the closed flag,
/// then the epoch tag.
const ENTERED_MASK: u64 = 0xFFFF;
const CLOSED: u64 = 1 << 16;
const TAG_SHIFT: u32 = 17;

/// The open, empty gate of epoch `epoch` (high bits of long epochs drop out).
fn gate_tag(epoch: u64) -> u64 {
    epoch << TAG_SHIFT
}

/// A job with the lifetime of its borrow erased; valid only inside `run`.
type JobPtr = *const (dyn Fn(usize) + Sync + 'static);

/// Keeps hot atomics on their own cache lines.
#[repr(align(128))]
struct Padded<T>(T);

struct Shared {
    /// Set to the next value once per `run`; workers wait for a new value.
    epoch: Padded<AtomicU64>,
    /// See the module notes ("Entry gate").
    gate: Padded<AtomicU64>,
    /// Admitted workers that finished the current job.
    done: Padded<AtomicUsize>,
    /// Per worker (index - 1): about to park, or parked.
    sleeping: Box<[Padded<AtomicBool>]>,
    /// Written only by `run` (see the module notes for the ordering).
    job: UnsafeCell<Option<JobPtr>>,
    stop: AtomicBool,
    /// An admitted worker's job panicked in the current `run`.
    panicked: AtomicBool,
    /// Workers past their start-up.
    ready: AtomicUsize,
    /// Test hook: workers that have seen a new epoch wait here before the gate.
    #[cfg(test)]
    hold: AtomicBool,
}

// SAFETY: everything but `job` is atomic. `job` is written only by `run`
// (which holds `&mut WorkerPool`, so there is one writer): before the epoch
// is published and after every admitted worker has reported `done`. Workers
// read it only after entering the gate and before reporting `done`, so the
// module notes' happens-before edges separate every write from every read.
// The pointee is `Sync`, so calling it from several threads at once is
// allowed.
unsafe impl Sync for Shared {}
// SAFETY: the raw job pointer is the only non-`Send` part; see above.
unsafe impl Send for Shared {}

/// CPUs this process may run on: the popcount of the process affinity mask
/// on Windows (`available_parallelism` counts CPUs outside the mask), else
/// `available_parallelism`; at least 1.
pub fn usable_cpus() -> usize {
    #[cfg(windows)]
    {
        use windows_sys::Win32::System::Threading::{GetCurrentProcess, GetProcessAffinityMask};
        let (mut process, mut system) = (0usize, 0usize);
        // SAFETY: the current-process pseudo-handle and two valid out pointers.
        let ok = unsafe { GetProcessAffinityMask(GetCurrentProcess(), &mut process, &mut system) };
        // Zero masks mean threads in several processor groups: fall back.
        if ok != 0 && process != 0 {
            return process.count_ones() as usize;
        }
    }
    thread::available_parallelism().map_or(1, |n| n.get())
}

/// Fixed render threads. `run` hands the caller (participant 0) and every
/// worker that arrives in time (1..=workers) the same job.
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
            gate: Padded(AtomicU64::new(gate_tag(0) | CLOSED)),
            done: Padded(AtomicUsize::new(0)),
            sleeping: (0..workers)
                .map(|_| Padded(AtomicBool::new(false)))
                .collect(),
            job: UnsafeCell::new(None),
            stop: AtomicBool::new(false),
            panicked: AtomicBool::new(false),
            ready: AtomicUsize::new(0),
            #[cfg(test)]
            hold: AtomicBool::new(false),
        });
        let mut handles = Vec::with_capacity(workers);
        for index in 1..=workers {
            let s = Arc::clone(&shared);
            let spawned = thread::Builder::new()
                .name(format!("organ-render-{index}"))
                .spawn(move || worker_main(&s, index));
            match spawned {
                Ok(handle) => handles.push(handle),
                // Indices stay contiguous with `sleeping`.
                Err(_) => break,
            }
        }
        while shared.ready.load(Ordering::Acquire) < handles.len() {
            thread::yield_now();
        }
        WorkerPool { shared, handles }
    }

    /// Worker threads (participants besides the caller).
    pub fn workers(&self) -> usize {
        self.handles.len()
    }

    /// Run `job(0)` on the calling thread and `job(i)` on each worker `i`
    /// that wakes before `job(0)` returns, each at most once; return when all
    /// of those have finished. A worker that arrives later skips this job, so
    /// `job` must share its work dynamically (`job(0)` alone must be able to
    /// do it all). A panic in the caller's share is resumed, and a panic in a
    /// worker's share is raised here, only after every admitted worker has
    /// finished.
    pub fn run(&mut self, job: &(dyn Fn(usize) + Sync)) {
        if self.handles.is_empty() {
            job(0);
            return;
        }
        let shared = &*self.shared;
        // SAFETY: only the lifetime is erased (same fat-pointer layout). The
        // pointer is read only by admitted workers, before they report
        // `done`, and this function does not return (or unwind) before all
        // of them have, so it never outlives `job`.
        let ptr: JobPtr =
            unsafe { std::mem::transmute::<*const (dyn Fn(usize) + Sync + '_), JobPtr>(job) };
        // SAFETY: no worker reads `job` now: the previous run's admitted
        // workers all reported `done`, and its gate stays closed to the rest.
        unsafe { *shared.job.get() = Some(ptr) };
        // The only writer of `epoch` is this function.
        let epoch = shared.epoch.0.load(Ordering::Relaxed).wrapping_add(1);
        // Every admitted worker finished the previous run, so nobody touches
        // `done`; the gate of `epoch` opens with nobody in.
        shared.done.0.store(0, Ordering::Relaxed);
        shared.gate.0.store(gate_tag(epoch), Ordering::Relaxed);
        // A1: publishes `job`, `done`, the gate and the job's input (Release,
        // and SeqCst for the wake-up protocol).
        shared.epoch.0.store(epoch, Ordering::SeqCst);
        for (handle, sleeping) in self.handles.iter().zip(shared.sleeping.iter()) {
            // A2. `unpark` neither allocates nor blocks.
            if sleeping.0.load(Ordering::SeqCst) {
                handle.thread().unpark();
            }
        }
        // `job` must stay alive until the admitted workers are done, so a
        // panic in our share waits for them before it unwinds.
        let own = panic::catch_unwind(AssertUnwindSafe(|| job(0)));
        let entered = (shared.gate.0.fetch_or(CLOSED, Ordering::AcqRel) & ENTERED_MASK) as usize;
        wait_for_done(&shared.done.0, entered);
        // SAFETY: every admitted worker has reported `done`, and the gate is
        // closed to the others, so none reads `job`.
        unsafe { *shared.job.get() = None };
        // Cleared before a resumed panic, so it cannot leak into a later run.
        let worker_panicked = shared.panicked.swap(false, Ordering::Relaxed);
        if let Err(payload) = own {
            panic::resume_unwind(payload);
        }
        if worker_panicked {
            panic!("a render worker panicked");
        }
    }

    /// Test hook: while set, workers that see a new epoch wait before the gate.
    #[cfg(test)]
    pub(crate) fn hold_workers(&self, hold: bool) {
        self.shared.hold.store(hold, Ordering::SeqCst);
    }
}

/// Spin until `done` reaches `target`; after `CALLER_SPIN`, yield on every
/// pass, so a worker that shares the caller's CPU can finish.
fn wait_for_done(done: &AtomicUsize, target: usize) {
    let started = Instant::now();
    let mut spins = 0u32;
    let mut yielding = false;
    while done.load(Ordering::Acquire) != target {
        if yielding {
            thread::yield_now();
            continue;
        }
        spin_loop();
        spins = spins.wrapping_add(1);
        if spins % SPINS_PER_CLOCK_READ == 0 && started.elapsed() >= CALLER_SPIN {
            yielding = true;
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
        #[cfg(test)]
        while shared.hold.load(Ordering::SeqCst) && !shared.stop.load(Ordering::Relaxed) {
            thread::yield_now();
        }
        if !enter(shared, epoch) {
            // Late: the caller finished without us. Never read `job` here.
            continue;
        }
        // SAFETY: `run` stored the pointer before publishing `epoch` (we
        // acquired it), and keeps the job alive until every admitted worker
        // has reported `done` below.
        if let Some(job) = unsafe { *shared.job.get() } {
            // SAFETY: as above; the job is `Sync`, so sharing it is fine.
            let job = unsafe { &*job };
            if let Err(payload) = panic::catch_unwind(AssertUnwindSafe(|| job(index))) {
                shared.panicked.store(true, Ordering::Relaxed);
                drop_payload(payload);
            }
        }
        // Always reported once admitted, also after a panic: `run` waits for it.
        shared.done.0.fetch_add(1, Ordering::Release);
    }
}

/// Enter the gate of `epoch`; false if it is closed or already belongs to a
/// later run.
fn enter(shared: &Shared, epoch: u64) -> bool {
    let open = gate_tag(epoch);
    let gate = &shared.gate.0;
    let mut current = gate.load(Ordering::Acquire);
    loop {
        if current & !ENTERED_MASK != open {
            return false;
        }
        match gate.compare_exchange_weak(current, current + 1, Ordering::Acquire, Ordering::Acquire)
        {
            Ok(_) => return true,
            Err(now) => current = now,
        }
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

    /// For the caller's share: wait until `n` workers have started theirs
    /// (they are admitted while the caller is still working).
    fn wait_for_workers(started: &AtomicUsize, n: usize) {
        while started.load(Ordering::Acquire) < n {
            thread::yield_now();
        }
    }

    fn wait_until_parked(pool: &WorkerPool) {
        let started = Instant::now();
        while !pool
            .shared
            .sleeping
            .iter()
            .all(|s| s.0.load(Ordering::SeqCst))
        {
            assert!(started.elapsed() < Duration::from_secs(5), "workers park");
            thread::sleep(Duration::from_millis(1));
        }
    }

    #[test]
    fn admitted_workers_run_once_and_are_waited_for() {
        with_watchdog(LIMIT, || {
            let mut pool = WorkerPool::new(3);
            assert_eq!(pool.workers(), 3);
            let started = AtomicUsize::new(0);
            let calls: Vec<AtomicU32> = (0..4).map(|_| AtomicU32::new(0)).collect();
            pool.run(&|i| {
                if i == 0 {
                    // Keep the gate open until all three are in.
                    wait_for_workers(&started, 3);
                } else {
                    started.fetch_add(1, Ordering::AcqRel);
                    // Finish well after the caller's share.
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
            let started = AtomicUsize::new(0);
            let ids: Vec<std::sync::Mutex<Option<thread::ThreadId>>> =
                (0..3).map(|_| std::sync::Mutex::new(None)).collect();
            pool.run(&|i| {
                *ids[i].lock().unwrap() = Some(thread::current().id());
                if i == 0 {
                    wait_for_workers(&started, 2);
                } else {
                    started.fetch_add(1, Ordering::AcqRel);
                }
            });
            let ids: Vec<_> = ids
                .into_iter()
                .map(|m| m.into_inner().unwrap().unwrap())
                .collect();
            assert_eq!(ids[0], thread::current().id());
            assert!(ids[0] != ids[1] && ids[1] != ids[2] && ids[0] != ids[2]);
        });
    }

    /// A work-sharing job like the engine's: `items` taken from a counter,
    /// each done once by whoever takes it.
    struct Shares {
        next: AtomicUsize,
        hits: Vec<AtomicU32>,
    }

    impl Shares {
        fn new(items: usize) -> Shares {
            Shares {
                next: AtomicUsize::new(0),
                hits: (0..items).map(|_| AtomicU32::new(0)).collect(),
            }
        }

        fn job(&self, work: Duration) {
            loop {
                let k = self.next.fetch_add(1, Ordering::Relaxed);
                let Some(hit) = self.hits.get(k) else { break };
                let until = Instant::now() + work;
                while Instant::now() < until {
                    spin_loop();
                }
                hit.fetch_add(1, Ordering::Relaxed);
            }
        }

        /// Every item done exactly once; resets for the next round.
        fn check_and_reset(&self) {
            for (k, hit) in self.hits.iter().enumerate() {
                assert_eq!(hit.swap(0, Ordering::Relaxed), 1, "item {k}");
            }
            self.next.store(0, Ordering::Relaxed);
        }
    }

    #[test]
    fn many_runs_never_lose_a_wake_up_or_an_item() {
        // Mixes back-to-back runs (workers still spinning) with pauses longer
        // than SPIN (workers parked) and pauses near SPIN (the next epoch
        // racing a worker that is about to park). Long items keep the gate
        // open long enough for woken workers to join.
        with_watchdog(LIMIT, || {
            let mut pool = WorkerPool::new(4);
            let shares = Shares::new(24);
            let joined = AtomicU64::new(0);
            let pauses = [0u64, 0, 30, 45, 50, 55, 70, 200];
            for round in 0..4000u64 {
                let work = Duration::from_micros(if round % 2 == 0 { 0 } else { 10 });
                pool.run(&|i| {
                    if i != 0 {
                        joined.fetch_add(1, Ordering::Relaxed);
                    }
                    shares.job(work);
                });
                shares.check_and_reset();
                let pause = pauses[(round % pauses.len() as u64) as usize];
                let until = Instant::now() + Duration::from_micros(pause);
                while Instant::now() < until {
                    spin_loop();
                }
            }
            assert!(joined.load(Ordering::Relaxed) > 0, "workers took part");
        });
    }

    #[test]
    fn run_does_not_wait_for_a_late_worker_which_never_touches_the_job() {
        with_watchdog(LIMIT, || {
            let mut pool = WorkerPool::new(3);
            pool.run(&|_| {});
            wait_until_parked(&pool);
            // Workers that see the next epoch cannot reach the gate.
            pool.hold_workers(true);
            let shares = Shares::new(50);
            let worker_calls = AtomicU32::new(0);
            {
                let job = |i: usize| {
                    if i != 0 {
                        worker_calls.fetch_add(1, Ordering::Relaxed);
                    }
                    shares.job(Duration::ZERO);
                };
                pool.run(&job);
            }
            // `run` returned without them, and the caller did all the work.
            shares.check_and_reset();
            assert_eq!(worker_calls.load(Ordering::Relaxed), 0);
            // Released, the late workers find the gate closed: they never
            // call the finished job.
            pool.hold_workers(false);
            thread::sleep(Duration::from_millis(20));
            wait_until_parked(&pool);
            assert_eq!(worker_calls.load(Ordering::Relaxed), 0);
            assert_eq!(pool.shared.done.0.load(Ordering::Relaxed), 0);
            // And they take part in the next run again.
            let started = AtomicUsize::new(0);
            pool.run(&|i| {
                if i == 0 {
                    wait_for_workers(&started, 3);
                } else {
                    started.fetch_add(1, Ordering::AcqRel);
                }
            });
        });
    }

    struct SharedSlice(*mut u64);
    // SAFETY: test helper; items are written by one participant each.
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
            let mut data = vec![0u64; 64 * 100];
            for round in 1..=300u64 {
                let next = AtomicUsize::new(0);
                let base = SharedSlice(data.as_mut_ptr());
                let (base, next) = (&base, &next);
                pool.run(&move |_| loop {
                    let k = next.fetch_add(1, Ordering::Relaxed);
                    if k >= 64 {
                        break;
                    }
                    // SAFETY: item k (100 elements) goes to one participant.
                    let mine =
                        unsafe { std::slice::from_raw_parts_mut(base.ptr().add(k * 100), 100) };
                    for x in mine {
                        *x = round;
                    }
                });
                assert!(data.iter().all(|&x| x == round));
            }
        });
    }

    #[test]
    fn worker_panic_is_raised_by_run_after_all_finished_and_the_pool_survives() {
        with_watchdog(LIMIT, || {
            let mut pool = WorkerPool::new(3);
            let started = AtomicUsize::new(0);
            let finished = AtomicU32::new(0);
            let result = panic::catch_unwind(AssertUnwindSafe(|| {
                pool.run(&|i| {
                    if i == 0 {
                        wait_for_workers(&started, 3);
                        return;
                    }
                    started.fetch_add(1, Ordering::AcqRel);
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
                2,
                "the others completed first"
            );
            // Still usable, and the panic does not stick.
            let calls = AtomicU32::new(0);
            pool.run(&|_| {
                calls.fetch_add(1, Ordering::Relaxed);
            });
            assert!(calls.load(Ordering::Relaxed) >= 1);
        });
    }

    #[test]
    fn caller_panic_waits_for_the_workers() {
        with_watchdog(LIMIT, || {
            let mut pool = WorkerPool::new(3);
            let started = AtomicUsize::new(0);
            let finished = AtomicU32::new(0);
            let result = panic::catch_unwind(AssertUnwindSafe(|| {
                pool.run(&|i| {
                    if i == 0 {
                        wait_for_workers(&started, 3);
                        panic!("test panic on the caller");
                    }
                    started.fetch_add(1, Ordering::AcqRel);
                    thread::sleep(Duration::from_millis(20));
                    finished.fetch_add(1, Ordering::Relaxed);
                })
            }));
            assert!(result.is_err());
            assert_eq!(finished.load(Ordering::Relaxed), 3);
            pool.run(&|_| {});
        });
    }

    #[test]
    fn caller_and_worker_panic_together_do_not_stick() {
        with_watchdog(LIMIT, || {
            let mut pool = WorkerPool::new(2);
            let started = AtomicUsize::new(0);
            let result = panic::catch_unwind(AssertUnwindSafe(|| {
                pool.run(&|i| {
                    if i == 0 {
                        wait_for_workers(&started, 2);
                    } else {
                        started.fetch_add(1, Ordering::AcqRel);
                    }
                    if i <= 1 {
                        panic!("test panic in participant {i}");
                    }
                })
            }));
            assert!(result.is_err());
            // A clean run afterwards does not panic.
            pool.run(&|_| {});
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
            wait_until_parked(&pool);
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
            let started = AtomicUsize::new(0);
            let flushed: Vec<AtomicBool> = (0..3).map(|_| AtomicBool::new(false)).collect();
            pool.run(&|i| {
                let product = std::hint::black_box(1e-38f32) * std::hint::black_box(1e-3f32);
                flushed[i].store(product == 0.0, Ordering::Relaxed);
                if i == 0 {
                    wait_for_workers(&started, 2);
                } else {
                    started.fetch_add(1, Ordering::AcqRel);
                }
            });
            if cfg!(target_arch = "x86_64") {
                assert!(flushed[1].load(Ordering::Relaxed) && flushed[2].load(Ordering::Relaxed));
            }
        });
    }

    #[test]
    fn gate_tags_never_match_another_epoch_or_a_closed_gate() {
        for e in [1u64, 2, 1 << 20, (1 << 47) - 1] {
            assert_ne!(gate_tag(e), gate_tag(e + 1));
            assert_eq!(gate_tag(e) & (ENTERED_MASK | CLOSED), 0);
            assert_ne!((gate_tag(e) | CLOSED) & !ENTERED_MASK, gate_tag(e));
        }
    }

    #[test]
    fn usable_cpus_is_at_least_one_and_at_most_the_machine() {
        let cpus = usable_cpus();
        assert!(cpus >= 1);
        assert!(
            cpus <= thread::available_parallelism()
                .map_or(1, |n| n.get())
                .max(64)
        );
    }
}
