//! The sound-source extension point: what an instance plays, independent of
//! envelope, gain, pan and bus, which the engine applies around it.

use crate::params::ParamTable;

/// Index of a source registered with the engine.
#[derive(Clone, Copy, PartialEq, Eq, Hash, Debug)]
pub struct SourceId(pub u32);

/// Parameters of one start.
#[derive(Clone, Copy, Debug)]
pub struct StartParams {
    /// Playback rate; for a wavetable, cycles per output frame.
    pub rate: f64,
    pub gain: f32,
    /// -1 (left) .. 1 (right).
    pub pan: f32,
    /// Longest release in milliseconds at the output (0 = the full recorded
    /// release). Only sample sources honour it.
    pub release_limit_ms: f32,
}

/// Per-instance state owned by the slot; plain data, no heap.
#[derive(Clone, Copy, Debug, Default)]
pub struct VoiceState {
    pub pos: f64,
    /// Second playhead (a sample source's release).
    pub pos2: f64,
    pub rate: f64,
    pub aux: [f32; 16],
    pub aux_i: [u32; 4],
    pub released: bool,
    /// Release limit read at key up (see `StartParams`).
    pub release_limit_ms: f32,
    /// The limit in frames once the release renders (0 = not limited).
    pub limit_frames: u32,
    /// Frames rendered since key up.
    pub released_frames: u32,
}

/// What a render call sees of the current block.
#[derive(Clone, Copy)]
pub struct BlockCtx<'a> {
    pub sample_rate: f32,
    pub frames: usize,
    /// Optional per-frame pitch factor (at least `frames` long).
    pub pitch: Option<&'a [f32]>,
    /// Live per-voice parameter blocks (read-only during a render).
    pub params: &'a ParamTable,
}

/// How an instance ends after key up.
#[derive(Clone, Copy, PartialEq, Debug)]
pub enum ReleaseMode {
    /// The engine fades the envelope out over `ms`.
    Ramp { ms: f32 },
    /// The source plays its own release and ends by returning a short render.
    Source,
}

pub trait Source: Send + Sync + 'static {
    fn start(&self, v: &mut VoiceState, p: &StartParams, random: f64);
    /// Overwrite l[..n], r[..n] with dry stereo (before envelope, gain, pan,
    /// bus). Return n; n < ctx.frames means the instance has ended after n frames.
    fn render(&self, v: &mut VoiceState, ctx: &BlockCtx, l: &mut [f32], r: &mut [f32]) -> usize;
    fn release_mode(&self) -> ReleaseMode;
    /// Key up, called only when release_mode() is Source.
    fn release(&self, _v: &mut VoiceState) {}
    fn attack_ms(&self) -> f32 {
        0.0
    }
    fn bytes(&self) -> usize;
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn voice_state_default_is_zeroed() {
        let v = VoiceState::default();
        assert_eq!(v.pos, 0.0);
        assert_eq!(v.pos2, 0.0);
        assert_eq!(v.rate, 0.0);
        assert_eq!(v.aux, [0.0; 16]);
        assert_eq!(v.aux_i, [0; 4]);
        assert!(!v.released);
        assert_eq!(v.release_limit_ms, 0.0);
        assert_eq!((v.limit_frames, v.released_frames), (0, 0));
    }
}
