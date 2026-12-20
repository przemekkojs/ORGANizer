"""Description of a generated room (numpy-free; the app imports it)."""
from __future__ import annotations

from dataclasses import dataclass

# Upper edges (Hz) of the decay bands; the last band runs to Nyquist.
BAND_EDGES_HZ: tuple[float, ...] = (180.0, 355.0, 2800.0, 5600.0)
MID_BAND = 2  # the band whose decay time is ``rt60_mid_s``
MAX_LENGTH_S = 10.0


@dataclass(frozen=True)
class ReverbSpec:
    rt60_mid_s: float
    # Decay time of each band relative to the mid band (low .. high).
    band_mult: tuple[float, ...]
    pre_delay_ms: float
    length_s: float
    seed: int

    def __post_init__(self) -> None:
        if len(self.band_mult) != len(BAND_EDGES_HZ) + 1:
            raise ValueError("band_mult needs one value per band")
        if self.rt60_mid_s <= 0 or min(self.band_mult) <= 0:
            raise ValueError("decay times must be positive")


# Small church ~1.5 s, medium ~4 s, large ~7 s; the highs die 2-3x faster than
# the mids and the lowest band ~1.3x faster (an absorbing room, not a tank).
BUILTIN_SPECS: dict[str, ReverbSpec] = {
    "small": ReverbSpec(1.5, (0.77, 0.9, 1.0, 0.6, 0.38), 8.0, 1.7, 101),
    "medium": ReverbSpec(4.0, (0.77, 0.9, 1.0, 0.6, 0.38), 14.0, 4.4, 202),
    "large": ReverbSpec(7.0, (0.77, 0.9, 1.0, 0.6, 0.38), 22.0, 7.7, 303),
}
