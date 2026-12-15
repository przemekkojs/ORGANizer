//! Fixed-size open-addressing map `u64 handle -> u32 slot`.
//!
//! Linear probing, backward-shift deletion (no tombstones), key 0 reserved as
//! empty. Handles are increasing integers, so the bucket is the handle masked
//! to the capacity: consecutive handles never collide. Allocates only in `new`.

use crate::HANDLE_MAP_CAPACITY;

const MASK: usize = HANDLE_MAP_CAPACITY - 1;
const _: () = assert!(HANDLE_MAP_CAPACITY.is_power_of_two());

pub struct HandleMap {
    keys: Box<[u64]>,
    vals: Box<[u32]>,
    len: usize,
}

#[inline]
fn bucket(handle: u64) -> usize {
    handle as usize & MASK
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

    #[test]
    fn insert_get_remove_with_collisions_and_wraparound() {
        let mut map = HandleMap::new();
        // The last bucket, so the chain wraps around to the start.
        let h = (CAP - 1) as u64;
        map.insert(h, 1);
        map.insert(h + CAP as u64, 2);
        map.insert(h + 2 * CAP as u64, 3);
        assert_eq!(map.get(h), Some(1));
        assert_eq!(map.get(h + CAP as u64), Some(2));
        assert_eq!(map.get(h + 2 * CAP as u64), Some(3));
        assert_eq!(map.remove(h + CAP as u64), Some(2));
        assert_eq!(map.get(h + CAP as u64), None);
        assert_eq!(map.get(h), Some(1));
        assert_eq!(map.get(h + 2 * CAP as u64), Some(3));
        assert_eq!(map.remove(h + CAP as u64), None);
        assert_eq!(map.remove(h), Some(1));
        assert_eq!(map.get(h + 2 * CAP as u64), Some(3));
        assert_eq!(map.len(), 1);
    }

    #[test]
    fn random_operations_match_std_hashmap() {
        let mut map = HandleMap::new();
        let mut reference = std::collections::HashMap::new();
        let mut seed: u64 = 0x9E37_79B9_7F4A_7C15;
        let mut next = || {
            seed = seed
                .wrapping_mul(6364136223846793005)
                .wrapping_add(1442695040888963407);
            seed >> 33
        };
        for _ in 0..200_000 {
            // Few distinct buckets, many colliding keys, so runs grow and wrap.
            let key = 1 + (next() % 64) * CAP as u64 + (CAP as u64 - 32 + next() % 64) % CAP as u64;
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
