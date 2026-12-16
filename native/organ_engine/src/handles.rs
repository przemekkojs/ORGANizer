//! Fixed-size open-addressing map `u64 handle -> u32 slot`.
//!
//! Linear probing, backward-shift deletion (no tombstones), key 0 reserved as
//! empty. The bucket is a Fibonacci hash of the handle: handles are increasing
//! integers, and with an identity bucket all live handles would form one long
//! run, so every remove would scan the rest of it. Allocates only in `new`.

use crate::HANDLE_MAP_CAPACITY;

const MASK: usize = HANDLE_MAP_CAPACITY - 1;
const BITS: u32 = HANDLE_MAP_CAPACITY.trailing_zeros();
const _: () = assert!(HANDLE_MAP_CAPACITY.is_power_of_two() && BITS > 0);

pub struct HandleMap {
    keys: Box<[u64]>,
    vals: Box<[u32]>,
    len: usize,
}

#[inline]
fn bucket(handle: u64) -> usize {
    (handle.wrapping_mul(0x9E37_79B9_7F4A_7C15) >> (64 - BITS)) as usize
}

impl HandleMap {
    pub fn new() -> HandleMap {
        HandleMap {
            keys: vec![0u64; HANDLE_MAP_CAPACITY].into_boxed_slice(),
            vals: vec![0u32; HANDLE_MAP_CAPACITY].into_boxed_slice(),
            len: 0,
        }
    }

    pub fn len(&self) -> usize {
        self.len
    }

    pub fn is_empty(&self) -> bool {
        self.len == 0
    }

    /// Insert or overwrite. Handle 0 is ignored (it marks an empty entry). At
    /// least one entry always stays empty so that probes end; a new handle
    /// beyond that is dropped (the engine keeps far fewer than the capacity).
    pub fn insert(&mut self, handle: u64, slot: u32) {
        debug_assert!(handle != 0, "handle 0 is reserved");
        if handle == 0 {
            return;
        }
        let mut i = bucket(handle);
        loop {
            let k = self.keys[i];
            if k == handle {
                self.vals[i] = slot;
                return;
            }
            if k == 0 {
                debug_assert!(self.len < HANDLE_MAP_CAPACITY - 1, "handle map full");
                if self.len >= HANDLE_MAP_CAPACITY - 1 {
                    return;
                }
                self.keys[i] = handle;
                self.vals[i] = slot;
                self.len += 1;
                return;
            }
            i = (i + 1) & MASK;
        }
    }

    fn find(&self, handle: u64) -> Option<usize> {
        if handle == 0 {
            return None;
        }
        let mut i = bucket(handle);
        loop {
            let k = self.keys[i];
            if k == handle {
                return Some(i);
            }
            if k == 0 {
                return None;
            }
            i = (i + 1) & MASK;
        }
    }

    pub fn get(&self, handle: u64) -> Option<u32> {
        self.find(handle).map(|i| self.vals[i])
    }

    pub fn remove(&mut self, handle: u64) -> Option<u32> {
        let mut hole = self.find(handle)?;
        let removed = self.vals[hole];
        // Backward shift: pull later entries of the run into the hole when
        // their home bucket is not between the hole and their position.
        let mut j = (hole + 1) & MASK;
        loop {
            let k = self.keys[j];
            if k == 0 {
                break;
            }
            let home = bucket(k);
            if (j.wrapping_sub(home) & MASK) >= (j.wrapping_sub(hole) & MASK) {
                self.keys[hole] = k;
                self.vals[hole] = self.vals[j];
                hole = j;
            }
            j = (j + 1) & MASK;
        }
        self.keys[hole] = 0;
        self.len -= 1;
        Some(removed)
    }
}

impl Default for HandleMap {
    fn default() -> Self {
        Self::new()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::HANDLE_MAP_CAPACITY as CAP;

    /// The first `n` handles (from 1) whose bucket satisfies `want`.
    fn handles_where(n: usize, want: impl Fn(usize) -> bool) -> Vec<u64> {
        (1u64..).filter(|&h| want(bucket(h))).take(n).collect()
    }

    #[test]
    fn insert_get_remove_with_collisions_and_wraparound() {
        let mut map = HandleMap::new();
        // Three handles in the last bucket: the chain wraps around to the start.
        let hs = handles_where(3, |b| b == MASK);
        let (h0, h1, h2) = (hs[0], hs[1], hs[2]);
        map.insert(h0, 1);
        map.insert(h1, 2);
        map.insert(h2, 3);
        assert_eq!((map.keys[MASK], map.keys[0], map.keys[1]), (h0, h1, h2));
        assert_eq!(map.get(h0), Some(1));
        assert_eq!(map.get(h1), Some(2));
        assert_eq!(map.get(h2), Some(3));
        assert_eq!(map.remove(h1), Some(2));
        assert_eq!(map.get(h1), None);
        assert_eq!(map.get(h0), Some(1));
        assert_eq!(map.get(h2), Some(3));
        // Backward shift moved h2 into the hole at index 0.
        assert_eq!((map.keys[0], map.keys[1]), (h2, 0));
        assert_eq!(map.remove(h1), None);
        assert_eq!(map.remove(h0), Some(1));
        assert_eq!(map.get(h2), Some(3));
        assert_eq!(map.keys[MASK], h2);
        assert_eq!(map.len(), 1);
    }

    #[test]
    fn random_operations_match_std_hashmap() {
        let mut map = HandleMap::new();
        let mut reference = std::collections::HashMap::new();
        // 512 handles in the 64 buckets around the wrap point, so runs grow,
        // collide and wrap.
        let pool = handles_where(512, |b| !(32..CAP - 32).contains(&b));
        let mut seed: u64 = 0x9E37_79B9_7F4A_7C15;
        let mut next = || {
            seed = seed
                .wrapping_mul(6364136223846793005)
                .wrapping_add(1442695040888963407);
            seed >> 33
        };
        for _ in 0..200_000 {
            let key = pool[next() as usize % pool.len()];
            if next() % 3 == 0 {
                assert_eq!(map.remove(key), reference.remove(&key));
            } else {
                let v = next() as u32;
                map.insert(key, v);
                reference.insert(key, v);
            }
            assert_eq!(map.get(key), reference.get(&key).copied());
        }
        assert_eq!(map.len(), reference.len());
        for (k, v) in &reference {
            assert_eq!(map.get(*k), Some(*v));
        }
    }

    /// Longest run of occupied entries (cyclic): bounds the probe steps of
    /// every get, insert and remove (backward shift scans to the run's end).
    fn longest_run(map: &HandleMap) -> usize {
        let start = map
            .keys
            .iter()
            .position(|&k| k == 0)
            .expect("an empty entry");
        let (mut best, mut run) = (0, 0);
        for i in 1..=CAP {
            if map.keys[(start + i) % CAP] != 0 {
                run += 1;
                best = best.max(run);
            } else {
                run = 0;
            }
        }
        best
    }

    #[test]
    fn consecutive_handles_keep_probe_runs_short() {
        let mut map = HandleMap::new();
        let first = 1_000_000u64;
        for h in first..first + 16384 {
            map.insert(h, h as u32);
        }
        let run = longest_run(&map);
        assert!(run <= 64, "longest probe run {run}");
        for h in first..first + 16384 {
            assert_eq!(map.remove(h), Some(h as u32));
            if h % 1024 == 0 {
                assert!(longest_run(&map) <= 64);
            }
        }
        assert!(map.is_empty());
    }

    #[test]
    fn insert_overwrites_and_missing_keys_are_none() {
        let mut map = HandleMap::new();
        assert_eq!(map.get(5), None);
        assert_eq!(map.remove(5), None);
        map.insert(5, 1);
        map.insert(5, 7);
        assert_eq!(map.get(5), Some(7));
        assert_eq!(map.len(), 1);
    }
}
