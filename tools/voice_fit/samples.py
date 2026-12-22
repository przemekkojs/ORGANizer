"""Sample discovery and loading: steady part (loop or envelope), attack, measured f0."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from voicelib.pitch import measure_pitch
from voicelib.wav import read_frames, read_wav_info

ATTACK_S = 0.3
F0_WARN_CENTS = 30.0
HOLDOUT = (range(36, 48), range(72, 84))
# The perceptual fit holds out every third note: its parameters are per register, so whole held octaves would
# leave the registers inside them without a training note.
PERCEPTUAL_HOLDOUT = (range(1, 128, 3),)
_NAME = re.compile(r"^(\d{3})")


@dataclass(frozen=True)
class Sample:
    voice_type: str
    midi: int
    path: Path
    rate: int
    mono: np.ndarray
    steady: slice
    attack: slice
    f0: float
    named_f0: float
    warnings: tuple[str, ...]


def discover(root: Path, voice_type: str) -> list[Path]:
    """WAVs under ``root/voice_type`` whose name starts with a 3-digit MIDI note, sorted by note."""
    folder = Path(root) / voice_type
    found = [p for p in folder.glob("*.wav") if _NAME.match(p.name)]
    return sorted(found, key=lambda p: int(_NAME.match(p.name).group(1)))


def named_frequency(midi: int, voice_type: str) -> float:
    """Frequency of the pitch a file is named for: 8' (mixtures 2', two octaves up)."""
    f = 440.0 * 2.0 ** ((midi - 69) / 12.0)
    return f * 4.0 if voice_type == "mixture" else f


def min_steady_frames(rate: int, f0: float) -> int:
    """4 periods plus one analysis window of 4 periods."""
    return 8 * math.ceil(rate / f0)


def _envelope_steady(x: np.ndarray, rate: int) -> slice:
    hop = max(1, rate // 100)
    n = len(x) // hop
    if n < 3:
        return slice(0, len(x))
    env = np.sqrt((x[: n * hop].reshape(n, hop) ** 2).mean(axis=1))
    level = np.percentile(env, 90)
    if level <= 0.0:
        raise ValueError("silent recording")
    above = np.nonzero(env >= 0.8 * level)[0]
    return slice(int(above[0]) * hop, (int(above[-1]) + 1) * hop)


def _broad_f0(x: np.ndarray, rate: int) -> float | None:
    """Autocorrelation pitch over 30..4000 Hz of up to 16384 frames; None if unvoiced."""
    seg = x[:16384] - x[:16384].mean()
    if len(seg) < 512:
        return None
    n = 1 << (2 * len(seg) - 1).bit_length()
    spec = np.fft.rfft(seg, n)
    acf = np.fft.irfft(spec * np.conj(spec))[: len(seg)]
    if acf[0] <= 0:
        return None
    acf = acf / acf[0]
    lo, hi = int(rate / 4000.0), min(int(rate / 30.0), len(seg) - 2)
    if hi <= lo + 2:
        return None
    seg_acf = acf[lo:hi]
    # first peak within 90 % of the best, so octave-below picks do not win
    best = seg_acf.max()
    if best < 0.3:
        return None
    k = int(np.nonzero((seg_acf >= 0.9 * best) & (seg_acf >= np.roll(seg_acf, 1)) & (seg_acf >= np.roll(seg_acf, -1)))[0][0]) + lo
    a, b, c = acf[k - 1], acf[k], acf[k + 1]
    denom = a - 2 * b + c
    shift = 0.5 * (a - c) / denom if denom != 0 else 0.0
    f = rate / (k + shift)
    return f if np.isfinite(f) and f > 0 else None


def load_sample(path: Path, voice_type: str) -> Sample:
    path = Path(path)
    m = _NAME.match(path.name)
    if m is None:
        raise ValueError(f"{path.name}: file name must start with a 3-digit MIDI note")
    midi = int(m.group(1))
    info = read_wav_info(path)
    x = read_frames(path, info, 0, info.frames).astype(np.float64).mean(axis=1)
    rate = info.sample_rate
    warnings: list[str] = []

    loops = [(l.start, min(l.end, info.frames)) for l in info.loops if l.start < min(l.end, info.frames)]
    named = named_frequency(midi, voice_type)
    steady = None
    if loops:
        start, end = max(loops, key=lambda t: t[1] - t[0])
        steady = slice(start, end)
        if end - start < min_steady_frames(rate, named):
            warnings.append(f"loop of {end - start} frames is too short: steady part found from the envelope")
            steady = None
    else:
        warnings.append("no loop markers: steady part found from the envelope")
    if steady is None:
        steady = _envelope_steady(x, rate)

    # a mixture is several ranks at once: no single pitch to measure, the tempered key is assumed
    f0 = named if voice_type == "mixture" else measure_pitch(path, info, named)
    if f0 is None:
        f0 = _broad_f0(x[steady], rate)
    if f0 is None:
        f0 = named
        warnings.append("pitch not measurable: using the file name")
    else:
        cents = 1200.0 * math.log2(f0 / named)
        if abs(cents) > F0_WARN_CENTS:
            warnings.append(f"measured pitch differs from the file name by {cents:+.0f} cents")

    need = min_steady_frames(rate, f0)
    if steady.stop - steady.start < need:
        raise ValueError(
            f"{path.name}: steady part is {steady.stop - steady.start} frames, needs at least {need}")
    attack = slice(0, min(int(ATTACK_S * rate), len(x)))
    return Sample(voice_type, midi, path, rate, x, steady, attack, float(f0), named, tuple(warnings))


def split_octaves(samples, holdout=HOLDOUT):
    """(train, held out): a sample is held out when its MIDI note is in any holdout range."""
    train, held = [], []
    for s in samples:
        (held if any(s.midi in r for r in holdout) else train).append(s)
    return train, held
