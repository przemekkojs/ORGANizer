"""Pitch of recorded pipes and the tuning a sample set was recorded in."""
import math
import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from pathlib import Path
from statistics import median

from voicelib.names import guess_voice_type
from voicelib.organ.model import SampleRef
from voicelib.temperament import Temperament
from voicelib.wav import WavInfo, read_frames

_NOISE_DUMMY_HZ = 100.0  # method 4 value written on noise pipes
_WINDOW = 8192  # most frames the autocorrelation looks at
# Octave ranks only: there the sounding pitch class is the key class.
_OCTAVE_HARMONICS = frozenset((2, 4, 8, 16, 32, 64))
_CELESTE = re.compile("c(e|é|�)leste|unda maris|coelestis|schwebung|vox angelica",
                      re.IGNORECASE)


def _positive(value: float | None) -> bool:
    return value is not None and math.isfinite(value) and value > 0


def _equal_hz(note: float, harmonic: float | None) -> float | None:
    """Equal-tempered A440 pitch of a key on a rank; None when it has none."""
    if not _positive(harmonic):
        return None
    try:
        hz = 440 * 2 ** ((note - 69) / 12) * harmonic / 8
    except OverflowError:
        return None
    return hz if _positive(hz) else None


def nominal_hz(pipe_note: int, harmonic: float | None) -> float | None:
    return _equal_hz(pipe_note, harmonic)


def sounding_note(pipe_note: int, harmonic: float | None) -> int | None:
    nominal = nominal_hz(pipe_note, harmonic)
    return None if nominal is None else round(69 + 12 * math.log2(nominal / 440))


def layer_recorded_pitch(sample: SampleRef, info: WavInfo | None, *,
                         pipe_harmonic: float | None = None) -> tuple[float | None, str]:
    """(Hz, source) of a recording as the definition or its smpl chunk states it."""
    hz, source = None, "unknown"
    if sample.pitch_method == 4:
        dummy = (sample.pitch_value == _NOISE_DUMMY_HZ
                 and pipe_harmonic is None and sample.pitch_harmonic is None)
        if not dummy:
            hz, source = sample.pitch_value, "definition"
    elif sample.pitch_method == 3 and sample.pitch_note is not None:
        hz, source = _equal_hz(sample.pitch_note, sample.pitch_harmonic), "equal-a440"
    elif sample.pitch_method in (1, 2) and info is not None and info.unity_note:  # 0 = unset
        note = info.unity_note + info.pitch_fraction / 2**32
        hz, source = _equal_hz(note, 8), "smpl"
    return (hz, source) if _positive(hz) else (None, "unknown")


def measure_pitch(path: Path, info: WavInfo, expected_hz: float) -> float | None:
    """Autocorrelation pitch near `expected_hz`; None when nothing is within 100 cents."""
    import numpy as np

    if not _positive(expected_hz):
        return None
    period = info.sample_rate / expected_hz
    if not 2 <= period * 0.94 or period * 1.06 >= _WINDOW / 2:
        return None
    low, high = math.floor(period * 0.94), math.ceil(period * 1.06)

    loops = [(item.start, min(item.end, info.frames), item.end <= info.frames)
             for item in info.loops if item.start < min(item.end, info.frames)]
    loop = max(loops, key=lambda item: item[1] - item[0], default=None)
    if loop is None:
        span = min(info.sample_rate // 2, info.frames)
        start = (info.frames - span) // 2
    else:
        start, span = loop[0], loop[1] - loop[0]
    try:
        frames = read_frames(path, info, start, min(span, _WINDOW))
    except (OSError, ValueError):
        return None
    size = len(frames) - high - 1  # the same number of products at every lag
    if size < high or not np.isfinite(frames).all():
        return None
    signal = frames.mean(axis=1, dtype=np.float64)
    signal -= signal.mean()

    head = signal[:size]
    scores = [float(head @ signal[lag:lag + size]) for lag in range(low - 1, high + 2)]
    best = max(range(1, len(scores) - 1), key=scores.__getitem__)
    before, peak, after = scores[best - 1:best + 2]
    if peak <= 0 or before > peak or after > peak:  # no peak inside the range
        return None
    curve = before - 2 * peak + after
    lag = low - 1 + best + (0.5 * (before - after) / curve if curve else 0.0)

    if loop is None or not loop[2]:
        hz = info.sample_rate / lag
    else:  # a loop holds a whole number of cycles
        hz = round(span / lag) * info.sample_rate / span
    if not _positive(hz) or abs(1200 * math.log2(hz / expected_hz)) > 100:
        return None
    return hz


@dataclass(frozen=True)
class PitchSample:
    sounding_note: int
    harmonic: float
    recorded_hz: float
    nominal_hz: float
    rank_name: str


@dataclass(frozen=True)
class SourceTuning:
    a4_hz: float
    offsets_cents: tuple[float, ...]  # C..B relative to A
    source: str  # "file" | "definition" | "measured" | "unknown"
    temperament_name: str | None
    samples_used: int

    def to_json(self) -> dict:
        return {**asdict(self), "offsets_cents": list(self.offsets_cents)}

    @classmethod
    def from_json(cls, d: dict) -> "SourceTuning":
        return cls(d["a4_hz"], tuple(d["offsets_cents"]), d["source"],
                   d["temperament_name"], d["samples_used"])


def _usable(sample: PitchSample) -> bool:
    return (sample.harmonic in _OCTAVE_HARMONICS
            and _positive(sample.recorded_hz) and _positive(sample.nominal_hz)
            and guess_voice_type(sample.rank_name) != "mixture"
            and not _CELESTE.search(sample.rank_name))


def estimate_tuning(samples: Iterable[PitchSample], source: str) -> SourceTuning:
    """A4 and temperament as the medians of the recorded deviations per pitch class."""
    values = [(s.sounding_note % 12,
               1200 * (math.log2(s.recorded_hz) - math.log2(s.nominal_hz)))
              for s in samples if _usable(s)]
    if values:
        middle = median(cents for _, cents in values)
        values = [(pc, cents) for pc, cents in values if abs(cents - middle) <= 60]
    if not values:
        return SourceTuning(440.0, (0.0,) * 12, "unknown", None, 0)
    classes = [[cents for pc, cents in values if pc == wanted] for wanted in range(12)]
    medians = [median(found) if len(found) >= 3 else middle for found in classes]
    return SourceTuning(round(440 * 2 ** (medians[9] / 1200), 2),
                        tuple(round(m - medians[9], 1) for m in medians),
                        source, None, len(values))


def tuning_from_temperament(t: Temperament) -> SourceTuning:
    return SourceTuning(t.a4_hz, t.offsets_cents, "file", t.name, 0)
