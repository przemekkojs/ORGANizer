//! Real-time core of the ORGANizer sound engine.

pub mod bus;
pub mod command;
pub mod delay;
pub mod denormal;
pub mod engine;
pub mod handles;
pub mod limiter;
pub mod params;
pub mod pool;
pub mod reverb;
pub mod sample;
pub mod sample_load;
pub mod sample_mem;
pub mod shelf;
pub mod source;
pub mod stats;
pub mod svf;
pub mod synth;
pub mod table;
pub mod voices;

pub use bus::BusParam;
pub use engine::{Engine, EngineConfig, EngineError};
pub use stats::StatsSnapshot;

#[cfg(feature = "python")]
mod py;

/// Highest polyphony limit (sounding plus releasing instances).
pub const MAX_POLYPHONY: u32 = 16384;
/// Slots in the pool: room for `MAX_POLYPHONY` plus as many fading stolen ones.
pub const SLOT_CAPACITY: usize = 32768;
/// Entries in the `handle -> slot` map (a power of two, twice `SLOT_CAPACITY`).
pub const HANDLE_MAP_CAPACITY: usize = 65536;
/// Most sources the engine can hold.
pub const MAX_SOURCES: usize = 262_144;
/// Output buses.
pub const MAX_BUSES: usize = 8;
/// Frames rendered per internal block.
pub const BLOCK: usize = 1024;
/// Fade-out length of a stolen instance.
pub const STEAL_FADE_MS: f32 = 8.0;
/// Fewer non-free slots than this render on the audio thread alone.
pub const PARALLEL_MIN_ACTIVE: usize = 64;
/// Slots of the dense active list handed out per unit of parallel work.
pub const RENDER_CHUNK: usize = 32;
/// Most render threads (the audio thread included) an engine starts.
pub const MAX_RENDER_THREADS: usize = 64;
