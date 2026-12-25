//! Fixed pool of instance slots with O(1) polyphony stealing.
//!
//! Every non-Free slot is in the dense list (swap-remove; each slot stores its
//! index there) and in exactly one of three intrusive FIFO lists, chosen by its
//! state: sounding (start order), releasing (release order), stolen (steal
//! order). A slot is only ever in one list, so one `prev`/`next` pair serves
//! all three. Free slots sit on a stack. Everything is allocated in `new`.

use crate::source::{SourceId, VoiceState};
use crate::{MAX_POLYPHONY, SLOT_CAPACITY};

const NIL: u32 = u32::MAX;
// Stealing keeps active() < MAX_POLYPHONY before a start, so a full pool always
// holds at least one Stolen slot to reuse.
const _: () = assert!((MAX_POLYPHONY as usize) < SLOT_CAPACITY);
const _: () = assert!(SLOT_CAPACITY < NIL as usize);

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum SlotState {
    Free,
    Sounding,
    Releasing,
    Stolen,
}

#[derive(Clone, Debug)]
pub struct Slot {
    pub state: SlotState,
    pub source: SourceId,
    pub bus: u8,
    pub lfo: bool,
    pub handle: u64,
    pub env: f32,
    /// Envelope change per frame: > 0 attack, < 0 fade (release or steal), 0 steady.
    pub env_step: f32,
    /// Set while rendering when the instance has ended; the engine frees it afterwards.
    pub finished: bool,
    pub gain_l: f32,
    pub gain_r: f32,
    /// Gain before the pan; `gain_l` / `gain_r` are derived from it.
    pub gain: f32,
    /// A pan ramp: its target, per-frame step and remaining frames (0 = none).
    pub to_l: f32,
    pub to_r: f32,
    pub step_l: f32,
    pub step_r: f32,
    pub pan_left: u32,
    pub voice: VoiceState,
    prev: u32,
    next: u32,
    dense: u32,
}

impl Slot {
    const EMPTY: Slot = Slot {
        state: SlotState::Free,
        source: SourceId(0),
        bus: 0,
        lfo: true,
        handle: 0,
        env: 0.0,
        env_step: 0.0,
        finished: false,
        gain_l: 0.0,
        gain_r: 0.0,
        gain: 0.0,
        to_l: 0.0,
        to_r: 0.0,
        step_l: 0.0,
        step_r: 0.0,
        pan_left: 0,
        voice: VoiceState {
            pos: 0.0,
            pos2: 0.0,
            rate: 0.0,
            aux: [0.0; 16],
            aux_i: [0; 4],
            released: false,
            release_limit_ms: 0.0,
            limit_frames: 0,
            released_frames: 0,
        },
        prev: NIL,
        next: NIL,
        dense: NIL,
    };
}

#[derive(Clone, Copy)]
struct List {
    head: u32,
    tail: u32,
}

impl List {
    const EMPTY: List = List {
        head: NIL,
        tail: NIL,
    };

    fn push_back(&mut self, slots: &mut [Slot], s: u32) {
        let slot = &mut slots[s as usize];
        slot.prev = self.tail;
        slot.next = NIL;
        if self.tail == NIL {
            self.head = s;
        } else {
            slots[self.tail as usize].next = s;
        }
        self.tail = s;
    }

    fn unlink(&mut self, slots: &mut [Slot], s: u32) {
        let (prev, next) = {
            let slot = &mut slots[s as usize];
            let links = (slot.prev, slot.next);
            slot.prev = NIL;
            slot.next = NIL;
            links
        };
        if prev == NIL {
            self.head = next;
        } else {
            slots[prev as usize].next = next;
        }
        if next == NIL {
            self.tail = prev;
        } else {
            slots[next as usize].prev = prev;
        }
    }
}

pub struct SlotPool {
    slots: Box<[Slot]>,
    dense: Box<[u32]>,
    dense_len: usize,
    free_stack: Box<[u32]>,
    free_len: usize,
    sounding: List,
    releasing: List,
    stolen: List,
    active: u32,
    limit: u32,
}

impl SlotPool {
    /// Allocates everything once; the limit starts at `MAX_POLYPHONY`.
    pub fn new() -> SlotPool {
        // Pop order 0, 1, 2, ... from the top of the stack.
        let free_stack: Box<[u32]> = (0..SLOT_CAPACITY as u32).rev().collect();
        SlotPool {
            slots: vec![Slot::EMPTY; SLOT_CAPACITY].into_boxed_slice(),
            dense: vec![0u32; SLOT_CAPACITY].into_boxed_slice(),
            dense_len: 0,
            free_stack,
            free_len: SLOT_CAPACITY,
            sounding: List::EMPTY,
            releasing: List::EMPTY,
            stolen: List::EMPTY,
            active: 0,
            limit: MAX_POLYPHONY,
        }
    }

    /// Clamped to 1..=MAX_POLYPHONY. Takes effect at the next `acquire`.
    pub fn set_limit(&mut self, max: u32) {
        self.limit = max.clamp(1, MAX_POLYPHONY);
    }

    pub fn limit(&self) -> u32 {
        self.limit
    }

    /// Sounding + Releasing (Stolen excluded).
    pub fn active(&self) -> u32 {
        self.active
    }

    /// Make room for one start (steal while active() >= limit), then take a slot.
    ///
    /// `on_steal` sees each slot this call moves to Stolen, after the move.
    /// The slot returned is Sounding, at the tail of the sounding list, with
    /// every public field reset (source 0, bus 0, handle 0, env 0, gains 0,
    /// default voice state). When no slot is free it is the oldest Stolen slot,
    /// reused without another `on_steal` call; a caller that keeps per-slot
    /// resources (the engine's source refcounts) frees `oldest_stolen()` itself
    /// first when `free_count()` is 0, so this fallback never drops them.
    pub fn acquire(&mut self, mut on_steal: impl FnMut(&mut Slot)) -> usize {
        while self.active >= self.limit {
            let victim = if self.releasing.head != NIL {
                self.releasing.head
            } else if self.sounding.head != NIL {
                self.sounding.head
            } else {
                break;
            };
            self.steal(victim as usize);
            on_steal(&mut self.slots[victim as usize]);
        }
        if self.free_len == 0 {
            // Unreachable while limit <= MAX_POLYPHONY < SLOT_CAPACITY (stealing
            // above leaves fewer than MAX_POLYPHONY sounding + releasing).
            debug_assert!(self.stolen.head != NIL, "full pool without a stolen slot");
            self.free(self.stolen.head as usize);
        }
        self.free_len -= 1;
        let s = self.free_stack[self.free_len];
        let slot = &mut self.slots[s as usize];
        *slot = Slot {
            state: SlotState::Sounding,
            dense: self.dense_len as u32,
            ..Slot::EMPTY
        };
        self.dense[self.dense_len] = s;
        self.dense_len += 1;
        self.sounding.push_back(&mut self.slots, s);
        self.active += 1;
        s as usize
    }

    /// Sounding -> Releasing (tail of the releasing list). Other states: no-op.
    pub fn release(&mut self, slot: usize) {
        if self.slots[slot].state != SlotState::Sounding {
            return;
        }
        let s = slot as u32;
        self.sounding.unlink(&mut self.slots, s);
        self.releasing.push_back(&mut self.slots, s);
        self.slots[slot].state = SlotState::Releasing;
    }

    /// Sounding or Releasing -> Stolen (tail of the stolen list), counted out
    /// of active(). Stolen and Free slots are left as they are.
    pub fn steal(&mut self, slot: usize) {
        let s = slot as u32;
        match self.slots[slot].state {
            SlotState::Sounding => self.sounding.unlink(&mut self.slots, s),
            SlotState::Releasing => self.releasing.unlink(&mut self.slots, s),
            SlotState::Stolen | SlotState::Free => return,
        }
        self.active -= 1;
        self.stolen.push_back(&mut self.slots, s);
        self.slots[slot].state = SlotState::Stolen;
    }

    /// Any -> Free, removed from its list and the dense list. Free: no-op.
    pub fn free(&mut self, slot: usize) {
        let s = slot as u32;
        match self.slots[slot].state {
            SlotState::Free => return,
            SlotState::Sounding => {
                self.sounding.unlink(&mut self.slots, s);
                self.active -= 1;
            }
            SlotState::Releasing => {
                self.releasing.unlink(&mut self.slots, s);
                self.active -= 1;
            }
            SlotState::Stolen => self.stolen.unlink(&mut self.slots, s),
        }
        // Swap-remove from the dense list.
        let d = self.slots[slot].dense as usize;
        self.dense_len -= 1;
        let last = self.dense[self.dense_len];
        self.dense[d] = last;
        self.slots[last as usize].dense = d as u32;
        let freed = &mut self.slots[slot];
        freed.dense = NIL;
        freed.state = SlotState::Free;
        self.free_stack[self.free_len] = s;
        self.free_len += 1;
    }

    /// Free slots left.
    pub fn free_count(&self) -> usize {
        self.free_len
    }

    /// The slot stolen longest ago, if any.
    pub fn oldest_stolen(&self) -> Option<usize> {
        (self.stolen.head != NIL).then_some(self.stolen.head as usize)
    }

    /// Dense list of every non-Free slot (order changes on `free`).
    pub fn active_slots(&self) -> &[u32] {
        &self.dense[..self.dense_len]
    }

    pub fn slot(&self, i: usize) -> &Slot {
        &self.slots[i]
    }

    pub fn slot_mut(&mut self, i: usize) -> &mut Slot {
        &mut self.slots[i]
    }

    /// The dense list (distinct indices, each `< SLOT_CAPACITY`) and a raw
    /// pointer to slot 0, for rendering slots on several threads. Both come
    /// from one exclusive borrow, so nothing else can change the pool while
    /// the list is borrowed; the caller must keep the `&mut Slot`s it makes
    /// from the pointer disjoint.
    pub fn render_view(&mut self) -> (&[u32], *mut Slot) {
        (&self.dense[..self.dense_len], self.slots.as_mut_ptr())
    }
}

impl Default for SlotPool {
    fn default() -> Self {
        Self::new()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{MAX_POLYPHONY, SLOT_CAPACITY};

    fn acquire_counting(pool: &mut SlotPool, stolen: &mut Vec<usize>) -> usize {
        let base = pool.slots.as_ptr() as usize;
        let size = std::mem::size_of::<Slot>();
        pool.acquire(|s: &mut Slot| stolen.push((s as *mut Slot as usize - base) / size))
    }

    #[test]
    fn steals_oldest_releasing_then_oldest_sounding() {
        let mut pool = SlotPool::new();
        pool.set_limit(3);
        let mut stolen = Vec::new();
        let a = acquire_counting(&mut pool, &mut stolen);
        let b = acquire_counting(&mut pool, &mut stolen);
        let c = acquire_counting(&mut pool, &mut stolen);
        assert_eq!(pool.active(), 3);
        for s in [a, b, c] {
            assert_eq!(pool.slot(s).state, SlotState::Sounding);
        }
        assert!(stolen.is_empty());
        pool.release(b);
        assert_eq!(pool.slot(b).state, SlotState::Releasing);
        let d = acquire_counting(&mut pool, &mut stolen);
        assert_eq!(stolen, vec![b]);
        assert_eq!(pool.slot(b).state, SlotState::Stolen);
        assert_eq!(pool.slot(d).state, SlotState::Sounding);
        assert_eq!(pool.active(), 3);
        let e = acquire_counting(&mut pool, &mut stolen);
        assert_eq!(stolen, vec![b, a]);
        assert_eq!(pool.slot(a).state, SlotState::Stolen);
        assert_eq!(pool.slot(e).state, SlotState::Sounding);
        assert_eq!(pool.active(), 3);
        assert_eq!(pool.active_slots().len(), 5);
    }

    #[test]
    fn releasing_order_is_by_release_time() {
        let mut pool = SlotPool::new();
        pool.set_limit(3);
        let mut stolen = Vec::new();
        let a = acquire_counting(&mut pool, &mut stolen);
        let _b = acquire_counting(&mut pool, &mut stolen);
        let c = acquire_counting(&mut pool, &mut stolen);
        pool.release(c);
        pool.release(a);
        acquire_counting(&mut pool, &mut stolen);
        assert_eq!(stolen, vec![c]);
        acquire_counting(&mut pool, &mut stolen);
        assert_eq!(stolen, vec![c, a]);
    }

    #[test]
    fn repress_during_release_keeps_both_instances() {
        let mut pool = SlotPool::new();
        pool.set_limit(8);
        let a = pool.acquire(|_| panic!("no steal expected"));
        pool.release(a);
        let a2 = pool.acquire(|_| panic!("no steal expected"));
        assert_ne!(a, a2);
        assert_eq!(pool.slot(a).state, SlotState::Releasing);
        assert_eq!(pool.slot(a2).state, SlotState::Sounding);
        let active: Vec<u32> = pool.active_slots().to_vec();
        assert!(active.contains(&(a as u32)) && active.contains(&(a2 as u32)));
        assert_eq!(pool.active(), 2);
    }

    #[test]
    fn stolen_slots_do_not_count_and_full_pool_reuses_oldest_stolen() {
        let mut pool = SlotPool::new();
        pool.set_limit(MAX_POLYPHONY);
        let mut stolen = Vec::new();
        let mut order = Vec::new();
        for _ in 0..SLOT_CAPACITY {
            order.push(acquire_counting(&mut pool, &mut stolen));
            assert!(pool.active() <= MAX_POLYPHONY);
        }
        // Every slot is taken: the first MAX_POLYPHONY were stolen in start order.
        assert_eq!(pool.active(), MAX_POLYPHONY);
        assert_eq!(pool.active_slots().len(), SLOT_CAPACITY);
        assert_eq!(stolen.len(), SLOT_CAPACITY - MAX_POLYPHONY as usize);
        assert_eq!(stolen[..], order[..stolen.len()]);
        // The next start steals the oldest sounding one and reuses the oldest stolen slot.
        let next = acquire_counting(&mut pool, &mut stolen);
        assert_eq!(next, order[0]);
        assert_eq!(*stolen.last().unwrap(), order[stolen.len() - 1]);
        assert_eq!(pool.slot(next).state, SlotState::Sounding);
        assert_eq!(pool.active(), MAX_POLYPHONY);
        assert_eq!(pool.active_slots().len(), SLOT_CAPACITY);
        let again = acquire_counting(&mut pool, &mut stolen);
        assert_eq!(again, order[1]);
    }

    #[test]
    fn lowering_limit_then_acquire_steals_down_to_limit() {
        let mut pool = SlotPool::new();
        let mut stolen = Vec::new();
        for _ in 0..10 {
            acquire_counting(&mut pool, &mut stolen);
        }
        assert_eq!(pool.active(), 10);
        pool.set_limit(4);
        acquire_counting(&mut pool, &mut stolen);
        assert_eq!(pool.active(), 4);
        assert_eq!(stolen.len(), 7);
    }

    fn list_order(pool: &SlotPool, list: List) -> Vec<u32> {
        let mut out = Vec::new();
        let mut s = list.head;
        let mut prev = NIL;
        while s != NIL {
            assert_eq!(pool.slots[s as usize].prev, prev);
            out.push(s);
            prev = s;
            s = pool.slots[s as usize].next;
        }
        assert_eq!(list.tail, prev);
        out
    }

    fn check_invariants(pool: &SlotPool) {
        let sounding = list_order(pool, pool.sounding);
        let releasing = list_order(pool, pool.releasing);
        let stolen = list_order(pool, pool.stolen);
        for (list, state) in [
            (&sounding, SlotState::Sounding),
            (&releasing, SlotState::Releasing),
            (&stolen, SlotState::Stolen),
        ] {
            for &s in list {
                assert_eq!(pool.slot(s as usize).state, state);
            }
        }
        assert_eq!(pool.active() as usize, sounding.len() + releasing.len());
        assert_eq!(
            pool.active_slots().len(),
            sounding.len() + releasing.len() + stolen.len()
        );
        assert_eq!(pool.active_slots().len() + pool.free_len, SLOT_CAPACITY);
        for (d, &s) in pool.active_slots().iter().enumerate() {
            assert_eq!(pool.slots[s as usize].dense as usize, d);
            assert_ne!(pool.slot(s as usize).state, SlotState::Free);
        }
    }

    #[test]
    fn random_operations_keep_lists_consistent() {
        let mut pool = SlotPool::new();
        pool.set_limit(40);
        let mut seed: u64 = 12345;
        let mut next = || {
            seed = seed
                .wrapping_mul(6364136223846793005)
                .wrapping_add(1442695040888963407);
            (seed >> 33) as usize
        };
        for step in 0..20_000 {
            let used = pool.active_slots().len();
            match next() % 5 {
                0 | 1 => {
                    pool.acquire(|_| {});
                    // The limit (also a lowered one) holds after every start.
                    assert!(pool.active() <= pool.limit());
                }
                2 if used > 0 => pool.release(pool.active_slots()[next() % used] as usize),
                3 if used > 0 => pool.steal(pool.active_slots()[next() % used] as usize),
                4 if used > 0 => pool.free(pool.active_slots()[next() % used] as usize),
                _ => {}
            }
            if step % 997 == 0 {
                pool.set_limit(1 + (next() % 60) as u32);
            }
            check_invariants(&pool);
        }
    }

    #[test]
    fn free_count_and_oldest_stolen_let_the_caller_reclaim() {
        let mut pool = SlotPool::new();
        pool.set_limit(2);
        assert_eq!(pool.free_count(), SLOT_CAPACITY);
        assert_eq!(pool.oldest_stolen(), None);
        let a = pool.acquire(|_| {});
        let b = pool.acquire(|_| {});
        pool.acquire(|_| {});
        pool.acquire(|_| {});
        assert_eq!(pool.free_count(), SLOT_CAPACITY - 4);
        assert_eq!(pool.oldest_stolen(), Some(a));
        pool.free(a);
        assert_eq!(pool.oldest_stolen(), Some(b));
        assert_eq!(pool.free_count(), SLOT_CAPACITY - 3);
    }

    #[test]
    fn acquire_resets_engine_fields() {
        let mut pool = SlotPool::new();
        let a = pool.acquire(|_| {});
        pool.slot_mut(a).env_step = 0.5;
        pool.slot_mut(a).finished = true;
        pool.free(a);
        let b = pool.acquire(|_| {});
        assert_eq!(a, b);
        assert_eq!(pool.slot(b).env_step, 0.0);
        assert!(!pool.slot(b).finished);
    }

    #[test]
    fn free_removes_from_lists_and_dense_list() {
        let mut pool = SlotPool::new();
        pool.set_limit(4);
        let a = pool.acquire(|_| {});
        let b = pool.acquire(|_| {});
        let c = pool.acquire(|_| {});
        pool.release(b);
        pool.free(b);
        pool.steal(c);
        pool.free(c);
        pool.free(a);
        assert_eq!(pool.active(), 0);
        assert!(pool.active_slots().is_empty());
        for s in [a, b, c] {
            assert_eq!(pool.slot(s).state, SlotState::Free);
        }
        // Lists are empty again: a fresh round steals in the new start order.
        let mut stolen = Vec::new();
        let x = acquire_counting(&mut pool, &mut stolen);
        for _ in 0..4 {
            acquire_counting(&mut pool, &mut stolen);
        }
        assert_eq!(stolen, vec![x]);
    }
}
