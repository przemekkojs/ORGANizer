"""Messages between the app and the fit process (no numpy): frozen and picklable."""
from __future__ import annotations

from dataclasses import dataclass

from sound.synth.fit_data import Correction


@dataclass(frozen=True)
class FitRequest:
    library_root: str
    rel_path: str         # "<import folder>/<file>.voice"
    voice_type: str       # of the synth voice
    footage: str | None
    choruses: int         # the voice's parameter, 0 = auto


@dataclass(frozen=True)
class FitProgress:
    done: int
    total: int


@dataclass(frozen=True)
class FitResult:
    correction: Correction
    volume_db: float
    noise: float
    attack: float
    measured_knots: tuple[int, ...]  # registers with recordings (MIDI notes)
    filled_knots: tuple[int, ...]    # registers copied from a neighbour
    limited: int                     # values cut at the correction limit
    skipped: tuple[str, ...]         # recordings left out, with why


@dataclass(frozen=True)
class FitFailed:
    message: str
