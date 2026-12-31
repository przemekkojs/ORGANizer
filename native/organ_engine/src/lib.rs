//! Real-time core of the ORGANizer sound engine.

pub mod bus;
pub mod command;
pub mod delay;
pub mod denormal;
pub mod engine;
pub mod handles;
pub mod limiter;
pub mod params;
pub mod pcm;
pub mod pool;
pub mod reverb;
#[cfg(feature = "sampler")]
pub mod sample;
#[cfg(feature = "sampler")]
pub mod sample_load;
#[cfg(feature = "sampler")]
pub mod sample_mem;
pub mod shelf;
pub mod source;
pub mod stats;
pub mod svf;
#[cfg(feature = "synth")]
pub mod synth;
pub mod table;
pub mod voice_limit;
pub mod voices;

pub use bus::BusParam;
pub use engine::{Engine, EngineConfig, EngineError};
pub use stats::StatsSnapshot;

#[cfg(feature = "python")]
mod py;

/// Highest polyphony limit (sounding plus releasing instances). An edition
/// build sets a lower one with `ORGAN_MAX_POLYPHONY`.
pub const MAX_POLYPHONY: u32 = compiled_limit(option_env!("ORGAN_MAX_POLYPHONY"), 16384);
/// Most voices that can hold sources at once (`ORGAN_MAX_VOICES`).
pub const MAX_VOICES: u32 = compiled_limit(option_env!("ORGAN_MAX_VOICES"), 256);
/// Voice numbers of the fixed voices (`sound/section.py`): they hold no place
/// under `MAX_VOICES`. They end with the parameter blocks.
pub const FIXED_VOICES: std::ops::Range<u32> = 256..params::MAX_PARAM_BLOCKS as u32;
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

/// A limit given at compile time: 1..=`highest`, `highest` when unset. Anything
/// else stops the build.
const fn compiled_limit(text: Option<&str>, highest: u32) -> u32 {
    let Some(text) = text else { return highest };
    let digits = text.as_bytes();
    let mut value: u32 = 0;
    let mut i = 0;
    while i < digits.len() {
        assert!(digits[i].is_ascii_digit(), "a limit must be a whole number");
        value = value * 10 + (digits[i] - b'0') as u32;
        assert!(value <= highest, "a limit is above its highest value");
        i += 1;
    }
    assert!(value >= 1, "a limit must be at least 1");
    value
}
