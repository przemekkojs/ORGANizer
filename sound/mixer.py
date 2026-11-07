"""Polyphonic mixer: preallocated slot arrays, a shared table pool, stealing.

``process`` runs the numba ``render`` kernel into one reused output buffer; the
returned array is a view that the next ``process`` call overwrites.
"""
from __future__ import annotations

from collections.abc import Hashable

import numpy as np

from sound.kernel import FREE, RELEASING, SOUNDING, STOLEN, render
from sound.pipes import TABLE_SIZE, VirtualPipe

_INITIAL_TABLES = 16
_INITIAL_FRAMES = 1024
# Per-pipe gain: one 8' pipe sounds at about -33 dBFS RMS (0.02-0.04), a
# 100-pipe chord with random phases stays near RMS 0.3 (peaks ~1.2), so the kernel's tanh is only a safety
# limiter (see tests/sound/test_mixer.py for the documented bounds).
DEFAULT_GAIN = 0.05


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
                self._state[slot] = SOUNDING
                self._gain[slot] = gain
                return
            self._detach(key)
        if self._active() >= self._max:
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

    def note_off(self, key: Hashable) -> None:
        """Start the release; the key stays mapped so a re-press resumes the slot."""
        slot = self._slot_of.get(key)
        if slot is None:
            return
        st = self._state[slot]
        if st == SOUNDING:
            self._state[slot] = RELEASING
        elif st != RELEASING:
            self._detach(key)

    def release_all(self) -> None:
        for key in list(self._slot_of):
            self.note_off(key)

    def process(self, frames: int) -> np.ndarray:
        if frames > self._out.shape[0]:
            self._out = np.zeros(frames, dtype=np.float32)
        out = self._out[:frames]
        render(out, self._pool, self._state, self._phase, self._inc, self._gain,
               self._env, self._tbl_off, self._attack_step, self._release_step,
               self._master)
        return out

    def set_master(self, value: float) -> None:
        self._master = min(1.0, max(0.0, float(value)))

    @property
    def active_count(self) -> int:
        """Sounding plus normally releasing slots (stolen ramp-outs excluded)."""
        return self._active()

    def set_max_polyphony(self, n: int) -> None:
        self._max = max(1, int(n))
        needed = self._capacity_for(self._max)
        if needed > self._capacity:
            self._grow_slots(needed)
        while self._active() > self._max:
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

    def _grow_slots(self, n: int) -> None:
        old = (self._state, self._phase, self._inc, self._gain, self._env,
               self._tbl_off, self._age, self._keys)
        count = self._capacity
        self._allocate_slots(n)
        for new, prev in zip((self._state, self._phase, self._inc, self._gain,
                              self._env, self._tbl_off, self._age), old[:-1]):
            new[:count] = prev
        self._keys[:count] = old[-1]

    def _active(self) -> int:
        st = self._state
        return int(np.count_nonzero(st == SOUNDING) + np.count_nonzero(st == RELEASING))

    def _detach(self, key: Hashable) -> None:
        """Drop ``key``'s mapping and start its release if it still sounds."""
        slot = self._slot_of.pop(key, None)
        if slot is None:
            return
        self._keys[slot] = None
        if self._state[slot] == SOUNDING:
            self._state[slot] = RELEASING

    def _steal(self) -> None:
        """Fast ramp-out of the oldest releasing slot, else the oldest sounding one."""
        for wanted in (RELEASING, SOUNDING):
            candidates = np.flatnonzero(self._state == wanted)
            if candidates.size:
                slot = int(candidates[np.argmin(self._age[candidates])])
                key = self._keys[slot]
                if key is not None:
                    self._slot_of.pop(key, None)
                    self._keys[slot] = None
                self._state[slot] = STOLEN
                return

    def _free_slot(self) -> int:
        free = np.flatnonzero(self._state == FREE)
        if free.size:
            slot = int(free[0])
        else:
            # Every slot is busy with ramp-outs: reuse the quietest one.
            stolen = np.flatnonzero(self._state == STOLEN)
            slot = int(stolen[np.argmin(self._env[stolen])])
        key = self._keys[slot]
        if key is not None:  # freed by the kernel at the end of its release
            self._slot_of.pop(key, None)
            self._keys[slot] = None
        return slot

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
