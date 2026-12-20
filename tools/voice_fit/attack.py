"""Attack comparison: onset alignment and log band envelopes (envelopes only, no waveforms)."""
from __future__ import annotations

from pathlib import Path

import numpy as np

from sound.synth.voicing import TypeVoicing
from tools.voice_fit.render import a4_for, render_window
from tools.voice_fit.samples import HOLDOUT, discover, load_sample, split_octaves

BANDS = ((1, 1), (2, 4), (5, 10), (11, 32))
LENGTH_S = 0.3
STEP_S = 0.01
RENDER_S = 0.9       # rendered note: attack plus margin for the onset offset
LEAD_S = 0.4         # how much of the recording is searched for the onset
DB_RANGE = 70.0
SETTLE_STEPS = 5     # features are relative to the mean of the last 50 ms


def _onset(x: np.ndarray, rate: int) -> int:
    """First frame where the 10 ms envelope reaches 10 % of its maximum."""
    k = max(1, rate // 100)
    env = np.convolve(np.abs(x), np.ones(k) / k, mode="same")
    peak = env.max()
    if peak <= 0.0:
        raise ValueError("silent signal has no onset")
    return int(np.argmax(env >= 0.1 * peak))


def align(ref: np.ndarray, syn: np.ndarray, rate: int) -> int:
    """Samples by which ``ref`` starts later than ``syn`` (onsets at 10 % of the envelope maximum)."""
    return _onset(ref, rate) - _onset(syn, rate)


def attack_features(x: np.ndarray, rate: int, f0: float) -> np.ndarray:
    """Band power in dB, shape (4, 30): harmonics 1, 2-4, 5-10, 11+ every 10 ms over 300 ms."""
    steps = int(round(LENGTH_S / STEP_S))
    win = int(max(3 * rate / f0, 0.02 * rate))
    nfft = 1 << int(np.ceil(np.log2(win * 2)))
    freqs = np.fft.rfftfreq(nfft, 1.0 / rate)
    window = np.hanning(win)
    masks = [(freqs >= (lo - 0.5) * f0) & (freqs < min((hi + 0.5) * f0, rate / 2)) for lo, hi in BANDS]
    padded = np.concatenate([np.zeros(win), np.asarray(x, dtype=np.float64), np.zeros(win)])
    out = np.zeros((len(BANDS), steps))
    for i in range(steps):
        centre = int((i + 0.5) * STEP_S * rate) + win
        seg = padded[centre - win // 2: centre - win // 2 + win]
        power = np.abs(np.fft.rfft(seg * window, nfft)) ** 2
        for b, m in enumerate(masks):
            out[b, i] = power[m].sum()
    return 10.0 * np.log10(out + 1e-12)


def _relative(f: np.ndarray) -> np.ndarray:
    f = np.maximum(f, f.max() - DB_RANGE)
    return f - f[:, -SETTLE_STEPS:].mean(axis=1, keepdims=True)


def attack_distance(ref: np.ndarray, syn: np.ndarray) -> float:
    """RMS dB difference of the settled-relative envelopes."""
    return float(np.sqrt(np.mean((_relative(ref) - _relative(syn)) ** 2)))


class AttackEvaluator:
    """Reference attack envelopes with fixed onset offsets (measured once, from the steady fit)."""

    def __init__(self, root: Path, voice_type: str, steady: TypeVoicing, holdout=HOLDOUT) -> None:
        self.voice_type = voice_type
        samples = []
        for path in discover(Path(root), voice_type):
            try:
                s = load_sample(path, voice_type)
                a4_for(s)
            except ValueError:
                continue
            samples.append(s)
        if not samples:
            raise ValueError(f"no usable samples for {voice_type} under {root}")
        self.train, self.held = split_octaves(samples, holdout)
        self.refs: dict[int, np.ndarray] = {}
        self.syn_start: dict[int, int] = {}
        for s in samples:
            ref = s.mono[: int((LEAD_S + RENDER_S) * s.rate)]
            base = render_window(s, steady, RENDER_S, 0.0)
            offset = align(ref[: len(base)], base, s.rate)
            ref_start, syn_start = max(offset, 0), max(-offset, 0)
            seg = ref[ref_start: ref_start + int(LENGTH_S * s.rate)]
            self.refs[s.midi] = attack_features(seg, s.rate, s.f0)
            self.syn_start[s.midi] = syn_start

    def distance(self, candidate: TypeVoicing, samples=None) -> float:
        samples = self.train if samples is None else samples
        total = []
        for s in samples:
            syn = render_window(s, candidate, RENDER_S, 0.0)[self.syn_start[s.midi]:]
            total.append(attack_distance(self.refs[s.midi], attack_features(syn[: int(LENGTH_S * s.rate)], s.rate, s.f0)))
        return float(np.mean(total))
