//! Engine counters shared between the audio and control sides (atomics only,
//! so reading them never blocks the audio thread).

use std::sync::atomic::{AtomicU32, AtomicU64, AtomicUsize, Ordering::Relaxed};

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct StatsSnapshot {
    /// Sounding + releasing instances (stolen ones fading out excluded).
    pub active: u32,
    /// Instances stolen by the polyphony limit since the engine was made.
    pub stolen_total: u64,
    /// Sub-blocks in which the limiter reduced the gain.
    pub limiter_hits: u64,
    /// Rejected starts and renders, and blocks with non-finite samples.
    pub rejected: u64,
    pub render_ns_last: u64,
    /// Longest render since the previous `stats()`.
    pub render_ns_max: u64,
    /// Commands waiting on the control side for room in the ring.
    pub backlog: usize,
    /// Sources held by the engine (removed ones until their garbage is dropped).
    pub sources: u32,
    pub source_bytes: u64,
    pub threads: usize,
    /// Loudest output sample (pre-limiter, either channel) since the previous
    /// `stats()`, in thousandths of full scale (1000 = 0 dBFS).
    pub output_peak_milli: u32,
}

#[derive(Default)]
pub struct SharedStats {
    pub active: AtomicU32,
    pub stolen_total: AtomicU64,
    pub limiter_hits: AtomicU64,
    pub rejected: AtomicU64,
    pub render_ns_last: AtomicU64,
    pub render_ns_max: AtomicU64,
    pub backlog: AtomicUsize,
    pub sources: AtomicU32,
    pub source_bytes: AtomicU64,
    pub threads: AtomicUsize,
    pub output_peak_milli: AtomicU32,
    /// Test hook, not in the snapshot: jobs the pool's workers have run.
    pub worker_jobs: AtomicU64,
}

impl SharedStats {
    pub fn new(threads: usize) -> SharedStats {
        let stats = SharedStats::default();
        stats.threads.store(threads, Relaxed);
        stats
    }

    pub fn record_render(&self, ns: u64) {
        self.render_ns_last.store(ns, Relaxed);
        self.render_ns_max.fetch_max(ns, Relaxed);
    }

    /// Reads every counter; resets `render_ns_max` and `output_peak_milli`.
    pub fn snapshot(&self) -> StatsSnapshot {
        StatsSnapshot {
            active: self.active.load(Relaxed),
            stolen_total: self.stolen_total.load(Relaxed),
            limiter_hits: self.limiter_hits.load(Relaxed),
            rejected: self.rejected.load(Relaxed),
            render_ns_last: self.render_ns_last.load(Relaxed),
            render_ns_max: self.render_ns_max.swap(0, Relaxed),
            backlog: self.backlog.load(Relaxed),
            sources: self.sources.load(Relaxed),
            source_bytes: self.source_bytes.load(Relaxed),
            threads: self.threads.load(Relaxed),
            output_peak_milli: self.output_peak_milli.swap(0, Relaxed),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn render_max_resets_on_snapshot() {
        let stats = SharedStats::new(1);
        stats.record_render(50);
        stats.record_render(20);
        let s = stats.snapshot();
        assert_eq!((s.render_ns_last, s.render_ns_max, s.threads), (20, 50, 1));
        assert_eq!(stats.snapshot().render_ns_max, 0);
    }
}
