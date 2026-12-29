"""The accessories the synthesizer plays without pipes: bars, tubular bells, the
bass drum and the Zimbelstern (numpy).

Every sound is made from decaying partials, the same on every run. Buffers peak
near 1; ``_LEVELS`` sets how loud each is against the registers.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

import numpy as np

from sound.section import fixed
from sound.sources import Layer, PcmData
from sound.tuning import Tuning

_PEAK = 0.98
_HIGHEST = 0.45  # partials above this share of the sample rate are left out
_LONGEST_S = 5.0
_ATTACK_S = 0.001
_TAIL_S = 0.02  # the end of a struck buffer fades out over this
_T60 = 6.9  # time constants until 60 dB down


@dataclass(frozen=True)
class _Struck:
    partials: tuple[tuple[float, float, float], ...]  # (ratio, amplitude, tau share)
    tau_s: float  # of the lowest partial at 1 kHz
    stretch: float  # tau ~ (1 kHz / f) ** stretch
    attack_s: float = _ATTACK_S
    release_ms: float | None = None  # None: rings out


_STRUCK = {
    "glocken": _Struck(((1.0, 1.0, 1.0), (2.756, 0.35, 0.35), (5.404, 0.18, 0.15),
                        (8.933, 0.07, 0.08)), 0.8, 0.3),
    "celesta": _Struck(((1.0, 1.0, 1.0), (2.0, 0.08, 0.5), (3.99, 0.14, 0.25),
                        (9.2, 0.03, 0.1)), 0.7, 0.3, attack_s=0.004, release_ms=120.0),
    "xylophone": _Struck(((1.0, 1.0, 1.0), (3.0, 0.45, 0.4), (6.2, 0.2, 0.2)), 0.11, 0.3),
    # Tubular bells: the strike note with the tube's modes around it.
    "bells": _Struck(((0.5, 0.18, 1.4), (1.0, 1.0, 1.0), (1.19, 0.2, 0.8),
                      (2.0, 0.55, 0.7), (2.99, 0.4, 0.5), (4.17, 0.25, 0.3),
                      (5.55, 0.15, 0.2)), 1.1, 0.25),
}
# Peak gain in the engine (an 8' synth pipe peaks at about 0.06).
_LEVELS = {"glocken": 0.11, "celesta": 0.09, "xylophone": 0.14, "bells": 0.13,
           "grancassa": 0.4, "zimbelstern": 0.06}

# The Zimbelstern: small bells struck at random, turning round and round.
_STAR_S = 8.0
_STAR_STRIKES = 96  # about 12 a second
_STAR_NOTES = (96, 100, 103, 105, 108, 110)
_STAR_PARTIALS = ((1.0, 1.0, 1.0), (2.41, 0.35, 0.5), (3.9, 0.15, 0.3))
_STAR_TAU_S = 0.28
_STAR_RELEASE_MS = 400.0


def _partials(times: np.ndarray, frequency: float, partials, tau: float,
              sample_rate: int) -> np.ndarray:
    out = np.zeros(len(times))
    for ratio, amplitude, share in partials:
        partial = frequency * ratio
        if partial < _HIGHEST * sample_rate:
            out += amplitude * np.exp(-times / (tau * share)) * np.sin(2 * np.pi * partial * times)
    return out


def _shaped(samples: np.ndarray, sample_rate: int, attack_s: float) -> np.ndarray:
    """Raised from silence, faded to silence, peak ``_PEAK``."""
    rise = max(2, int(attack_s * sample_rate))
    fall = max(2, int(_TAIL_S * sample_rate))
    samples[:rise] *= np.linspace(0.0, 1.0, rise)
    samples[-fall:] *= np.linspace(1.0, 0.0, fall)
    return _normalised(samples)


def _normalised(samples: np.ndarray) -> np.ndarray:
    peak = np.abs(samples).max()
    return (samples * (_PEAK / peak if peak > 0 else 0.0)).astype(np.float32)


def _struck(kind: _Struck, frequency: float, sample_rate: int) -> np.ndarray:
    tau = kind.tau_s * (1000.0 / frequency) ** kind.stretch
    longest = tau * max(share for _r, _a, share in kind.partials)
    count = int(min(_LONGEST_S, _T60 * longest) * sample_rate)
    times = np.arange(count) / sample_rate
    out = _partials(times, frequency, kind.partials, tau, sample_rate)
    return _shaped(out, sample_rate, kind.attack_s)


def _grancassa(sample_rate: int, seed: int) -> np.ndarray:
    times = np.arange(int(2.0 * sample_rate)) / sample_rate
    # The skin: a mode that sags as the stroke dies, and its first overtone.
    frequency = 46.0 + 24.0 * np.exp(-times / 0.04)
    phase = 2 * np.pi * np.cumsum(frequency) / sample_rate
    out = np.exp(-times / 0.38) * np.sin(phase) + 0.35 * np.exp(-times / 0.2) * np.sin(1.59 * phase)
    # The beater: noise with everything above about 150 Hz cut away.
    noise = np.random.default_rng(seed).uniform(-1.0, 1.0, len(times))
    spectrum = np.fft.rfft(noise)
    spectrum *= 1.0 / (1.0 + (np.fft.rfftfreq(len(noise), 1.0 / sample_rate) / 150.0) ** 4)
    thud = np.fft.irfft(spectrum, len(noise))
    out += 0.5 * np.exp(-times / 0.05) * thud / np.abs(thud).max()
    return _shaped(out, sample_rate, 0.002)


def _zimbelstern(tuning: Tuning, sample_rate: int, seed: int) -> np.ndarray:
    length = int(_STAR_S * sample_rate)
    out = np.zeros(length)
    random = np.random.default_rng(seed)
    times = np.arange(int(6 * _STAR_TAU_S * sample_rate)) / sample_rate
    bells = [_shaped(_partials(times, tuning.key_frequency(note), _STAR_PARTIALS,
                               _STAR_TAU_S, sample_rate), sample_rate, _ATTACK_S)
             for note in _STAR_NOTES]
    # One strike in each slot, somewhere within it; never the same bell twice running.
    slot = length / _STAR_STRIKES
    last = -1
    for index in range(_STAR_STRIKES):
        bell = int(random.integers(len(bells) - 1))
        bell += bell >= last
        last = bell
        start = int((index + random.uniform(0.0, 0.8)) * slot)
        # A ring that runs past the end goes on at the start: the loop has no seam.
        at = (start + np.arange(len(times))) % length
        out[at] += random.uniform(0.45, 1.0) * bells[bell]
    return _normalised(out)


class _Pipe:
    audible = True

    def __init__(self, voice: Percussion, note: int, frequency: float) -> None:
        self._voice = voice
        self.note = note
        self.frequency = frequency
        self.mixer_gain = _LEVELS[voice.kind]
        self._data: PcmData | None = None

    def _build(self) -> PcmData:
        if self._data is None:
            self._data = self._voice.render(self.note, self.frequency)
        return self._data

    def layers(self) -> tuple[Layer, ...]:
        return (Layer(("pcm", self._voice.voice_id, self.note), self._build, 1.0),)


class Percussion:
    """A voice of the engine core, like ``sound.voice.Voice`` without pipes."""

    def __init__(self, voice_id: int, sample_rate: int, tuning: Tuning,
                 name: str | None = None) -> None:
        info = fixed(voice_id)
        self.voice_id = voice_id
        self.kind = info.key
        self.name = info.name if name is None else name
        self.footage = Fraction(info.footage)
        self.sample_rate = sample_rate
        self.tuning = tuning
        self._cache: dict[int, _Pipe] = {}

    def pipe(self, note: int) -> _Pipe:
        pipe = self._cache.get(note)
        if pipe is None:
            pipe = self._cache[note] = _Pipe(
                self, note, self.tuning.pipe_frequency(note, self.footage))
        return pipe

    def render(self, note: int, frequency: float) -> PcmData:
        seed = self.voice_id * 1000 + note
        loop, release_ms = False, None
        if self.kind == "zimbelstern":
            samples = _zimbelstern(self.tuning, self.sample_rate, seed)
            loop, release_ms = True, _STAR_RELEASE_MS
        elif self.kind == "grancassa":
            samples = _grancassa(self.sample_rate, seed)
        else:
            kind = _STRUCK[self.kind]
            samples = _struck(kind, frequency, self.sample_rate)
            release_ms = kind.release_ms
        return PcmData(samples, self.sample_rate, loop, release_ms, self.voice_id)

    def set_tuning(self, tuning: Tuning) -> None:
        self.tuning = tuning
        self._cache.clear()

    def set_sample_rate(self, rate: int) -> None:
        self.sample_rate = rate
        self._cache.clear()


def is_percussion(voice_id: int) -> bool:
    info = fixed(voice_id)
    return info is not None and info.key in _LEVELS


def make_percussion(voice_id: int, sample_rate: int, tuning: Tuning,
                    name: str | None = None) -> Percussion:
    return Percussion(voice_id, sample_rate, tuning, name)
