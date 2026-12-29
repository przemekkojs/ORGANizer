//! Live parameter blocks: per-voice vectors the control side writes through a
//! ring command and every source reads at render time. A glided change moves
//! the value from `prev` to `cur` over one block, so sources interpolate per
//! sample and nothing steps. Fixed size, no allocation after `new`.

/// Floats in one block.
pub const PARAM_BLOCK_LEN: usize = 16;
/// Blocks in the table (block index = voice id): the user's 256 and the fixed voices'.
pub const MAX_PARAM_BLOCKS: usize = 272;
/// Time constant of a glided change.
pub const PARAM_GLIDE_MS: f32 = 20.0;

type Block = [f32; PARAM_BLOCK_LEN];

pub struct ParamTable {
    prev: Box<[Block]>,
    cur: Box<[Block]>,
    target: Box<[Block]>,
    is_moving: Box<[bool]>,
    moving: Box<[u16]>,
    moving_len: usize,
}

impl Default for ParamTable {
    fn default() -> Self {
        Self::new()
    }
}

impl ParamTable {
    /// All zeros.
    pub fn new() -> ParamTable {
        let blocks = || vec![[0.0f32; PARAM_BLOCK_LEN]; MAX_PARAM_BLOCKS].into_boxed_slice();
        ParamTable {
            prev: blocks(),
            cur: blocks(),
            target: blocks(),
            is_moving: vec![false; MAX_PARAM_BLOCKS].into_boxed_slice(),
            moving: vec![0; MAX_PARAM_BLOCKS].into_boxed_slice(),
            moving_len: 0,
        }
    }

    /// `glide == false`: jump (prev = cur = target). Otherwise the block
    /// moves toward `values` over the next blocks.
    pub fn set(&mut self, block: u16, values: &Block, glide: bool) {
        let b = block as usize;
        if b >= MAX_PARAM_BLOCKS {
            return;
        }
        self.target[b] = *values;
        if glide {
            if !self.is_moving[b] {
                self.is_moving[b] = true;
                self.moving[self.moving_len] = block;
                self.moving_len += 1;
            }
        } else {
            self.prev[b] = *values;
            self.cur[b] = *values;
            if self.is_moving[b] {
                self.is_moving[b] = false;
                let at = self.moving[..self.moving_len]
                    .iter()
                    .position(|&m| m == block)
                    .unwrap_or(0);
                self.moving_len -= 1;
                self.moving[at] = self.moving[self.moving_len];
            }
        }
    }

    /// Once per block, before the sources render.
    pub fn advance(&mut self, frames: usize, sample_rate: f32) {
        self.prev.copy_from_slice(&self.cur);
        if self.moving_len == 0 {
            return;
        }
        let k = 1.0 - (-(frames as f32) / (PARAM_GLIDE_MS / 1000.0 * sample_rate.max(1.0))).exp();
        let mut i = 0;
        while i < self.moving_len {
            let b = self.moving[i] as usize;
            let mut settled = true;
            for j in 0..PARAM_BLOCK_LEN {
                let t = self.target[b][j];
                let c = self.cur[b][j] + (t - self.cur[b][j]) * k;
                self.cur[b][j] = c;
                if (t - c).abs() >= 1e-6 {
                    settled = false;
                }
            }
            if settled {
                self.cur[b] = self.target[b];
                self.is_moving[b] = false;
                self.moving_len -= 1;
                self.moving[i] = self.moving[self.moving_len];
            } else {
                i += 1;
            }
        }
    }

    /// `(prev, cur)`; out of range reads `(0, 0)`.
    pub fn get(&self, block: u16, index: usize) -> (f32, f32) {
        let b = block as usize;
        if b >= MAX_PARAM_BLOCKS || index >= PARAM_BLOCK_LEN {
            return (0.0, 0.0);
        }
        (self.prev[b][index], self.cur[b][index])
    }

    /// Test accessor: blocks still gliding.
    pub fn moving_len(&self) -> usize {
        self.moving_len
    }
}
