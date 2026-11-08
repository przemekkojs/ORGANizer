"""Polyphonic mixer: preallocated slot arrays, a shared table pool, stealing.

``process`` runs the numba ``render`` kernel into one reused output buffer; the
returned array is a view that the next ``process`` call overwrites.

Per-note bookkeeping never scans all slots (up to ``2 * 16384``):

- the active count is kept incrementally and reset from ``render``'s return
  value after every pass (the kernel frees finished releases on its own);
- free slots come from a stack; the slots the kernel freed are collected by
  one scan only when the stack runs dry after a ``process`` (at most once per
  audio callback, which already walks every slot);
- stealing pops the oldest entry of two min-heaps of ``age << 32 | slot``
  (releasing, sounding). Entries are dropped lazily: one is valid only while
  its slot still has that state and age. A heap is rebuilt from the arrays
  when stale entries make it longer than ``2 * capacity``.
"""
from __future__ import annotations

import heapq
from collections.abc import Hashable

import numpy as np

from sound.kernel import FREE, RELEASING, SOUNDING, STOLEN, render
from sound.pipes import TABLE_SIZE, VirtualPipe
from sound.settings import MAX_POLYPHONY

_INITIAL_TABLES = 16
_INITIAL_FRAMES = 1024
# Per-pipe gain: one 8' pipe sounds at about -33 dBFS RMS (0.02-0.04), a
# 100-pipe chord with random phases stays near RMS 0.3 (peaks ~1.2), so the kernel's tanh is only a safety
# limiter (see tests/sound/test_mixer.py for the documented bounds).
DEFAULT_GAIN = 0.05
_SLOT_BITS = 16
# Heap entries pack (age << _SLOT_BITS) | slot into int64; slots must fit.
assert 2 * MAX_POLYPHONY <= 1 << _SLOT_BITS
_SLOT_MASK = (1 << _SLOT_BITS) - 1


def _ramp_step(ms: float, sample_rate: int) -> float:
    samples = max(1.0, ms * sample_rate / 1000.0)
    return 1.0 / samples


class Mixer:
    def __init__(self, sample_rate: int, max_polyphony: int,
                 attack_ms: float = 8.0, release_ms: float = 60.0,
                 seed: int | None = None):
        self.sample_rate = int(sample_rate)
        # Random start phases: the same pitch on several stops (and octave
        # partials of a chord) adds incoherently (~sqrt(N)), not N times.
        self._rng = np.random.default_rng(seed)
        self._attack_step = _ramp_step(attack_ms, self.sample_rate)
        self._release_step = _ramp_step(release_ms, self.sample_rate)
        self._master = 1.0
        self._max = max(1, int(max_polyphony))
        self._capacity = 0
        self._free: list[int] = []      # FREE slots, lowest index on top
        self._maybe_freed = False       # render ran since the last free scan
        self._quiet: list[int] = []     # STOLEN slots, quietest last
        self._sounding_heap: list[int] = []
        self._releasing_heap: list[int] = []
        self._active_n = 0              # SOUNDING + RELEASING slots
        self._allocate_slots(self._capacity_for(self._max))
        self._pool = np.zeros(_INITIAL_TABLES * TABLE_SIZE, dtype=np.float32)
        self._pool_used = 0
        self._table_offsets: dict[VirtualPipe, int] = {}
        self._slot_of: dict[Hashable, int] = {}
        self._out = np.zeros(_INITIAL_FRAMES, dtype=np.float32)
        self._clock = 0

    # -- public API -----------------------------------------------------

    def note_on(self, key: Hashable, pipe: VirtualPipe,
                gain: float = DEFAULT_GAIN) -> None:
        if not pipe.audible:
            return
        offset = self._table_offset(pipe)
        inc = pipe.frequency / self.sample_rate
        slot = self._slot_of.get(key)
        if slot is not None:
            st = self._state[slot]
            if (st in (SOUNDING, RELEASING) and self._tbl_off[slot] == offset
                    and self._inc[slot] == inc):
                # Same pipe again: resume from the current envelope, no click.
                if st == RELEASING:
                    self._state[slot] = SOUNDING
                    self._push(self._sounding_heap, slot)
                self._gain[slot] = gain
                return
            self._detach(key)
        if self._active_n >= self._max:
            self._steal()
        slot = self._free_slot()
        self._state[slot] = SOUNDING
        self._phase[slot] = self._rng.random()  # attack ramps from 0: no click
        self._inc[slot] = inc
        self._gain[slot] = gain
        self._env[slot] = 0.0
        self._tbl_off[slot] = offset
        self._clock += 1
        self._age[slot] = self._clock
        self._keys[slot] = key
        self._slot_of[key] = slot
        self._active_n += 1
        self._push(self._sounding_heap, slot)

    def note_off(self, key: Hashable) -> None:
        """Start the release; the key stays mapped so a re-press resumes the slot."""
        slot = self._slot_of.get(key)
        if slot is None:
            return
        st = self._state[slot]
        if st == SOUNDING:
            self._state[slot] = RELEASING
            self._push(self._releasing_heap, slot)
        elif st != RELEASING:
            self._detach(key)

    def release_all(self) -> None:
        for key in list(self._slot_of):
            self.note_off(key)

    def process(self, frames: int) -> np.ndarray:
        if frames > self._out.shape[0]:
            self._out = np.zeros(frames, dtype=np.float32)
        out = self._out[:frames]
        self._active_n = int(render(
            out, self._pool, self._state, self._phase, self._inc, self._gain,
            self._env, self._tbl_off, self._attack_step, self._release_step,
            self._master))
        self._maybe_freed = True
        self._quiet.clear()  # envelopes moved on
        return out

    def set_master(self, value: float) -> None:
        self._master = min(1.0, max(0.0, float(value)))

    @property
    def active_count(self) -> int:
        """Sounding plus normally releasing slots (stolen ramp-outs excluded)."""
        return self._active_n

    def set_max_polyphony(self, n: int) -> None:
        self._max = max(1, int(n))
        needed = self._capacity_for(self._max)
        if needed > self._capacity:
            self._grow_slots(needed)
        while self._active_n > self._max:
            self._steal()

    def is_sounding(self, key: Hashable) -> bool:
        slot = self._slot_of.get(key)
        return slot is not None and self._state[slot] == SOUNDING

    # -- slots ----------------------------------------------------------

    @staticmethod
    def _capacity_for(max_polyphony: int) -> int:
        # Room for the stolen slots that are still ramping out.
        return 2 * max_polyphony

    def _allocate_slots(self, n: int) -> None:
        self._capacity = n
        self._state = np.zeros(n, dtype=np.int8)
        self._phase = np.zeros(n, dtype=np.float64)
        self._inc = np.zeros(n, dtype=np.float64)
        self._gain = np.zeros(n, dtype=np.float32)
        self._env = np.zeros(n, dtype=np.float32)
        self._tbl_off = np.zeros(n, dtype=np.int64)
        self._age = np.zeros(n, dtype=np.int64)
        self._keys: list[Hashable | None] = [None] * n
        self._free = list(range(n - 1, -1, -1))

    def _grow_slots(self, n: int) -> None:
        old = (self._state, self._phase, self._inc, self._gain, self._env,
               self._tbl_off, self._age, self._keys)
        count = self._capacity
        free = self._free
        self._allocate_slots(n)
        for new, prev in zip((self._state, self._phase, self._inc, self._gain,
                              self._env, self._tbl_off, self._age), old[:-1]):
            new[:count] = prev
        self._keys[:count] = old[-1]
        # Slot indices are unchanged, so the heaps stay valid; the new slots
        # go below the old free ones on the stack.
        self._free = list(range(n - 1, count - 1, -1)) + free

    def _detach(self, key: Hashable) -> None:
        """Drop ``key``'s mapping and start its release if it still sounds."""
        slot = self._slot_of.pop(key, None)
        if slot is None:
            return
        self._keys[slot] = None
        if self._state[slot] == SOUNDING:
            self._state[slot] = RELEASING
            self._push(self._releasing_heap, slot)

    def _push(self, heap: list[int], slot: int) -> None:
        heapq.heappush(heap, (int(self._age[slot]) << _SLOT_BITS) | slot)
        if len(heap) > 2 * self._capacity + 64:
            wanted = SOUNDING if heap is self._sounding_heap else RELEASING
            self._rebuild_heap(heap, wanted)

    def _rebuild_heap(self, heap: list[int], wanted: int) -> None:
        """Replace ``heap`` by exactly its valid entries (a sorted list is a heap).

        At most ``capacity`` entries remain, so this runs at most once per
        ``capacity`` pushes."""
        slots = np.flatnonzero(self._state == wanted)
        entries = (self._age[slots] << _SLOT_BITS) | slots
        entries.sort()
        heap[:] = entries.tolist()

    def _pop_oldest(self, heap: list[int], wanted: int) -> int:
        """Pop the oldest slot still in state ``wanted`` (or -1), dropping stale entries."""
        state, age = self._state, self._age
        while heap:
            entry = heapq.heappop(heap)
            slot = entry & _SLOT_MASK
            if state[slot] == wanted and age[slot] == entry >> _SLOT_BITS:
                return slot
        return -1

    def _steal(self) -> None:
        """Fast ramp-out of the oldest releasing slot, else the oldest sounding one."""
        slot = self._pop_oldest(self._releasing_heap, RELEASING)
        if slot < 0:
            slot = self._pop_oldest(self._sounding_heap, SOUNDING)
            if slot < 0:
                return
        key = self._keys[slot]
        if key is not None:
            self._slot_of.pop(key, None)
            self._keys[slot] = None
        self._state[slot] = STOLEN
        self._active_n -= 1

    def _free_slot(self) -> int:
        if not self._free and self._maybe_freed:
            # Collect what the kernel freed: every FREE slot, since none is on
            # the (empty) stack. Only the kernel frees slots.
            self._maybe_freed = False
            self._free = np.flatnonzero(self._state == FREE)[::-1].tolist()
        if self._free:
            slot = self._free.pop()
        else:
            # Every slot is busy with ramp-outs: reuse the quietest one.
            slot = self._quietest_stolen()
        key = self._keys[slot]
        if key is not None:  # freed by the kernel at the end of its release
            self._slot_of.pop(key, None)
            self._keys[slot] = None
        return slot

    def _quietest_stolen(self) -> int:
        """Quietest STOLEN slot, from a list sorted at most once per ``process``.

        Reached only when all ``2 * max_polyphony`` slots are busy, so at least
        ``max_polyphony`` are stolen and one sort serves that many reuses.
        Slots stolen after the sort wait for the next one."""
        while self._quiet:
            slot = self._quiet.pop()
            if self._state[slot] == STOLEN:
                return slot
        stolen = np.flatnonzero(self._state == STOLEN)
        order = np.argsort(-self._env[stolen], kind="stable")
        self._quiet = stolen[order].tolist()
        return self._quiet.pop()

    # -- table pool -----------------------------------------------------

    def _table_offset(self, pipe: VirtualPipe) -> int:
        offset = self._table_offsets.get(pipe)
        if offset is not None:
            return offset
        offset = self._pool_used
        end = offset + TABLE_SIZE
        if end > self._pool.shape[0]:
            grown = np.zeros(max(end, 2 * self._pool.shape[0]), dtype=np.float32)
            grown[:offset] = self._pool[:offset]
            self._pool = grown
        self._pool[offset:end] = pipe.make_sound()
        self._pool_used = end
        self._table_offsets[pipe] = offset
        return offset
