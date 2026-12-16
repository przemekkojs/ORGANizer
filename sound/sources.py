"""What a pipe asks the engine to play: layers over uploaded source data."""
from __future__ import annotations

from collections.abc import Callable, Hashable
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class TableData:
    table: np.ndarray        # float32, power-of-two length
    attack_ms: float = 8.0
    release_ms: float = 60.0


@dataclass(frozen=True)
class Layer:
    source_key: Hashable          # one engine source per key (cached)
    build: Callable[[], object]   # returns source data (TableData now)
    rate: float                   # source-defined advance per output frame
    gain: float = 1.0
    pan: float = 0.0
