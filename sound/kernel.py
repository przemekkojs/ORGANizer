"""Real-time mixing kernel: every per-sample operation in one numba function.

Slot states: ``FREE`` (0), ``SOUNDING`` (1, attack then sustain), ``RELEASING``
(2, normal release ramp) and ``STOLEN`` (3, fast ramp-out of a stolen slot, at
``STEAL_SPEEDUP`` times the release speed). Releasing and stolen slots become
``FREE`` when their envelope reaches 0.
"""
from __future__ import annotations

import math

import numpy as np
from numba import njit

from sound.pipes import TABLE_SIZE

FREE = 0
SOUNDING = 1
RELEASING = 2
STOLEN = 3
STEAL_SPEEDUP = 8.0


@njit(cache=True, fastmath=True)
def render(out: np.ndarray, pool: np.ndarray, state: np.ndarray, phase: np.ndarray,
           inc: np.ndarray, gain: np.ndarray, env: np.ndarray, tbl_off: np.ndarray,
           attack_step: float, release_step: float, master: float) -> int:
    """Mix every non-free slot into ``out``; return the sounding plus
    releasing slot count afterwards (what ``Mixer.active_count`` reports)."""
    frames = out.shape[0]
    active = 0
    for i in range(frames):
        out[i] = 0.0
    steal_step = release_step * STEAL_SPEEDUP
    size = TABLE_SIZE
    for s in range(state.shape[0]):
        st = state[s]
        if st == FREE:
            continue
        p = phase[s]
        step = inc[s]
        g = gain[s]
        e = env[s]
        off = tbl_off[s]
        for i in range(frames):
            if st == SOUNDING:
                if e < 1.0:
                    e += attack_step
                    if e > 1.0:
                        e = 1.0
            else:
                e -= release_step if st == RELEASING else steal_step
                if e <= 0.0:
                    e = 0.0
                    st = FREE
                    break
            pos = p * size
            i0 = int(pos)
            frac = pos - i0
            if i0 >= size:
                i0 = size - 1
            i1 = i0 + 1
            if i1 >= size:
                i1 = 0
            a = pool[off + i0]
            b = pool[off + i1]
            out[i] += (a + (b - a) * frac) * g * e
            p += step
            while p >= 1.0:
                p -= 1.0
        phase[s] = p
        env[s] = e
        state[s] = st
        if st == SOUNDING or st == RELEASING:
            active += 1
    for i in range(frames):
        out[i] = math.tanh(out[i]) * master
    return active
