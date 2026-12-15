//! Real-time core of the ORGANizer sound engine.

pub mod handles;
pub mod source;
pub mod table;
pub mod voices;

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
