//! Which voices hold sources, so that no more than `MAX_VOICES` ever do. Voice
//! numbers are the caller's; control side only. The fixed voices
//! (`FIXED_VOICES`) are tracked but hold no place.

use std::collections::HashMap;

use crate::{FIXED_VOICES, MAX_VOICES};

#[derive(Default)]
pub struct VoiceLedger {
    /// source id -> voice
    owner: HashMap<u32, u32>,
    /// voice (not a fixed one) -> how many sources it holds
    held: HashMap<u32, u32>,
}

impl VoiceLedger {
    /// Whether `voice` may take another source.
    pub fn allows(&self, voice: u32) -> bool {
        FIXED_VOICES.contains(&voice)
            || self.held.contains_key(&voice)
            || (self.held.len() as u32) < MAX_VOICES
    }

    pub fn add(&mut self, source: u32, voice: u32) {
        self.remove(source);
        self.owner.insert(source, voice);
        if !FIXED_VOICES.contains(&voice) {
            *self.held.entry(voice).or_insert(0) += 1;
        }
    }

    /// Forget a source; unknown ids are ignored.
    pub fn remove(&mut self, source: u32) {
        if let Some(voice) = self.owner.remove(&source) {
            if let Some(count) = self.held.get_mut(&voice) {
                *count -= 1;
                if *count == 0 {
                    self.held.remove(&voice);
                }
            }
        }
    }

    /// Count sources for other voices, all at once; `false` (and nothing
    /// changes) when the result would take too many. Unknown ids are ignored.
    pub fn reassign(&mut self, moves: &[(u32, u32)]) -> bool {
        let before: Vec<(u32, u32)> = moves
            .iter()
            .filter_map(|&(source, _)| Some((source, *self.owner.get(&source)?)))
            .collect();
        for &(source, _) in &before {
            self.remove(source);
        }
        let mut fits = true;
        for &(source, voice) in moves {
            if before.iter().any(|&(known, _)| known == source) {
                fits &= self.allows(voice);
                self.add(source, voice);
            }
        }
        if !fits {
            for &(source, voice) in &before {
                self.add(source, voice);
            }
        }
        fits
    }
}
