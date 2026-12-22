"""Deterministic per-pipe random source (no numpy)."""
from __future__ import annotations

import random

VARIATION_SALT = 0x5EED_0F_0A6A


def pipe_random(voice_id: int, rank: float, note: int) -> random.Random:
    """The same ``(voice, rank, note)`` always gives the same sequence."""
    return random.Random((voice_id * 1_000_003 + round(rank * 1009) + note) ^ VARIATION_SALT)
