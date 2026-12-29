"""What a pipe asks the engine to play: layers over uploaded source data."""
from __future__ import annotations

from collections.abc import Callable, Hashable
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class SourceRef:
    """A preloaded engine source; NativeMixer never uploads or removes it."""
    source_id: int


@dataclass(frozen=True)
class TableData:
    table: np.ndarray        # float32, power-of-two length
    attack_ms: float = 8.0
    release_ms: float = 60.0


@dataclass(frozen=True)
class SynthData:
    tables: np.ndarray    # float32 (4, 2048)
    statics: np.ndarray   # float32 (23,)
    block: int            # voice id: the live parameter block it reads
    sample_rate: int


@dataclass(frozen=True)
class PcmData:
    """A mono buffer (``Engine.add_pcm``). The layer's rate is a pitch ratio."""
    samples: np.ndarray       # float32, not empty, finite
    sample_rate: int          # the buffer's own
    loop: bool
    release_ms: float | None  # None: rings out after key up (never for a loop)
    voice: int                # the fixed voice it belongs to


@dataclass(frozen=True)
class Layer:
    source_key: Hashable          # one engine source per key (cached)
    build: Callable[[], object]   # returns source data (TableData now)
    rate: float                   # source-defined advance per output frame
    gain: float = 1.0
    pan: float = 0.0
    release_limit_ms: float = 0.0  # ends a recorded release early; 0 = full
    lfo: bool = True  # False: the bus tremolo leaves it alone
