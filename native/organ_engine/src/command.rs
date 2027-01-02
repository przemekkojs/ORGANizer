//! Control -> audio commands and the control side of the engine.
//!
//! Commands travel through one lock-free SPSC ring (`rtrb`). When it is full
//! they wait, in order, in a control-side backlog that is pushed before every
//! new command, so nothing is dropped or reordered. Sources come back through
//! a second ring (garbage) once the audio side no longer uses them: the
//! control side drops the `Arc` there and reuses the id.

use std::collections::VecDeque;
use std::sync::Arc;

use rtrb::{Consumer, Producer, PushError, RingBuffer};

use crate::voice_limit::VoiceLedger;
use crate::bus::BusParam;
use crate::params::PARAM_BLOCK_LEN;
use crate::reverb::Convolver;
use crate::source::{Source, SourceId, StartParams};
use crate::MAX_SOURCES;

/// Capacity of the command ring.
pub const COMMAND_CAPACITY: usize = 16384;
/// Capacity of the garbage ring.
pub const GARBAGE_CAPACITY: usize = 4096;

/// Capacity of the reverb garbage ring.
pub const REVERB_GARBAGE_CAPACITY: usize = 8;

/// A source the audio side no longer uses, on its way back to be dropped.
pub type Garbage = (SourceId, Arc<dyn Source>);

pub enum Command {
    /// The id is free on the audio side (it came back through the garbage ring).
    AddSource(SourceId, Arc<dyn Source>),
    RemoveSource(SourceId),
    /// Carries the id, not the `Arc`: the audio thread does no refcounting.
    Start {
        handle: u64,
        source: SourceId,
        bus: u8,
        params: StartParams,
        /// `false`: the bus tremolo leaves this instance alone.
        lfo: bool,
    },
    Release(u64),
    /// Move a sounding instance to a new pan.
    SetPan {
        handle: u64,
        pan: f32,
    },
    /// New release limit of a held instance (0 = full).
    SetReleaseLimit {
        handle: u64,
        ms: f32,
    },
    ReleaseAll,
    SetMaster(f32),
    /// Copy dry, wet and output samples into the analysis tap.
    SetTap(bool),
    /// The synth's treble shelf: centre and cut (0 = off).
    SetTreble {
        hz: f32,
        cut_db: f32,
    },
    /// Install a convolver (`None` = reverb off); the old one goes back
    /// through the reverb garbage ring.
    SetReverb(Option<Box<Convolver>>),
    /// Linear dry and room (wet) gains.
    SetMix {
        dry: f32,
        room: f32,
    },
    /// Stereo width of the wet signal (0..=2, 1 = unchanged).
    SetReverbWidth(f32),
    SetMaxPolyphony(u32),
    SetSampleRate(u32),
    SetBusParam {
        bus: u8,
        param: BusParam,
        value: f32,
    },
    SetParams {
        block: u16,
        values: [f32; PARAM_BLOCK_LEN],
        glide: bool,
    },
}

/// What a drain of the garbage ring released.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Drained {
    pub sources: u32,
    pub bytes: u64,
}

/// The control side; lives behind the engine's control mutex.
pub struct Controller {
    producer: Producer<Command>,
    backlog: VecDeque<Command>,
    garbage: Consumer<Garbage>,
    reverb_garbage: Option<Consumer<Box<Convolver>>>,
    free_ids: Vec<u32>,
    next_id: u32,
    pub voices: VoiceLedger,
}

/// The ring on which the audio side returns replaced convolvers.
pub fn reverb_ring() -> (Producer<Box<Convolver>>, Consumer<Box<Convolver>>) {
    RingBuffer::new(REVERB_GARBAGE_CAPACITY)
}

/// Both rings: the `Controller` and the audio side's ends.
pub fn channels() -> (Controller, Consumer<Command>, Producer<Garbage>) {
    let (producer, commands) = RingBuffer::new(COMMAND_CAPACITY);
    let (garbage_tx, garbage) = RingBuffer::new(GARBAGE_CAPACITY);
    let controller = Controller {
        producer,
        backlog: VecDeque::new(),
        garbage,
        reverb_garbage: None,
        free_ids: Vec::new(),
        next_id: 0,
        voices: VoiceLedger::default(),
    };
    (controller, commands, garbage_tx)
}

impl Controller {
    /// The consumer end of the reverb garbage ring (`reverb_ring`).
    pub fn attach_reverb_garbage(&mut self, ring: Consumer<Box<Convolver>>) {
        self.reverb_garbage = Some(ring);
    }

    /// Move as much of the backlog into the ring as fits, oldest first.
    pub fn push_backlog(&mut self) {
        while let Some(cmd) = self.backlog.pop_front() {
            if let Err(PushError::Full(cmd)) = self.producer.push(cmd) {
                self.backlog.push_front(cmd);
                break;
            }
        }
    }

    /// Queue a command behind everything sent before it.
    pub fn send(&mut self, cmd: Command) {
        self.push_backlog();
        if !self.backlog.is_empty() {
            self.backlog.push_back(cmd);
        } else if let Err(PushError::Full(cmd)) = self.producer.push(cmd) {
            self.backlog.push_back(cmd);
        }
    }

    pub fn backlog_len(&self) -> usize {
        self.backlog.len()
    }

    /// Drop every source the audio side handed back and free its id.
    pub fn drain_garbage(&mut self) -> Drained {
        let mut drained = Drained::default();
        if let Some(ring) = self.reverb_garbage.as_mut() {
            while let Ok(convolver) = ring.pop() {
                drop(convolver);
            }
        }
        while let Ok((id, source)) = self.garbage.pop() {
            drained.sources += 1;
            drained.bytes += source.bytes() as u64;
            drop(source);
            self.free_ids.push(id.0);
        }
        drained
    }

    /// A free id (reused ones first), or `None` when all `MAX_SOURCES` are taken.
    pub fn alloc_id(&mut self) -> Option<SourceId> {
        if let Some(id) = self.free_ids.pop() {
            return Some(SourceId(id));
        }
        if (self.next_id as usize) < MAX_SOURCES {
            self.next_id += 1;
            return Some(SourceId(self.next_id - 1));
        }
        None
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::table::TableSource;

    fn release(c: &mut Consumer<Command>) -> Option<u64> {
        match c.pop() {
            Ok(Command::Release(h)) => Some(h),
            Ok(_) => panic!("unexpected command"),
            Err(_) => None,
        }
    }

    #[test]
    fn full_ring_spills_into_backlog_in_order() {
        let (mut ctl, mut commands, _garbage) = channels();
        let total = COMMAND_CAPACITY as u64 + 100;
        for h in 0..total {
            ctl.send(Command::Release(h));
        }
        assert_eq!(ctl.backlog_len(), 100);
        let mut seen = Vec::new();
        while let Some(h) = release(&mut commands) {
            seen.push(h);
        }
        ctl.send(Command::Release(total)); // pushes the backlog first
        assert_eq!(ctl.backlog_len(), 0);
        while let Some(h) = release(&mut commands) {
            seen.push(h);
        }
        assert_eq!(seen, (0..=total).collect::<Vec<_>>());
    }

    #[test]
    fn ids_come_back_through_garbage() {
        let (mut ctl, _commands, mut garbage) = channels();
        assert_eq!(ctl.alloc_id(), Some(SourceId(0)));
        assert_eq!(ctl.alloc_id(), Some(SourceId(1)));
        let src: Arc<dyn Source> =
            Arc::new(TableSource::new(vec![0.0; 4].into(), 0.0, 0.0).unwrap());
        let weak = Arc::downgrade(&src);
        assert!(garbage.push((SourceId(0), src)).is_ok());
        assert_eq!(
            ctl.drain_garbage(),
            Drained {
                sources: 1,
                bytes: 16
            }
        );
        assert!(weak.upgrade().is_none(), "dropped on the control side");
        assert_eq!(ctl.alloc_id(), Some(SourceId(0)));
        assert_eq!(ctl.alloc_id(), Some(SourceId(2)));
    }
}
