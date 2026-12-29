"""Sampler mode: an accessory played from its set of WAV files (numpy).

The files play as recorded: a note without a file is the nearest one,
resampled, and each set is brought to the level of the synthesized accessory,
so a file made near full scale is not deafening.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from sound.native_mixer import DEFAULT_GAIN
from sound.section import fixed
from sound.sources import Layer, PcmData
from voicelib.percussion import PercussionStore
from voicelib.wav import UnsupportedAudio, read_frames, read_wav_info

# The peak gain in the engine: ``sound.percussion``'s levels (a sampler-only
# build has no synthesizer), and Orage at its synthesized pipes' gain.
SAMPLE_LEVELS = {"glocken": 0.11, "celesta": 0.09, "xylophone": 0.14, "bells": 0.13,
                 "grancassa": 0.4, "zimbelstern": 0.06, "orage": DEFAULT_GAIN * 0.5}
# Loops run until switched off; the celesta is damped; the rest ring out.
_RELEASE_MS = {"zimbelstern": 400.0, "orage": 400.0, "celesta": 120.0}
_LOOPS = ("zimbelstern", "orage")
_SEAM_S = 0.02
_QUIETEST_PEAK = 0.01  # a set quieter than this is not turned up further


class PercussionSetError(Exception):
    """Nothing of the set can be played."""


def _read(path: Path) -> tuple[np.ndarray, int]:
    """The file as a finite mono buffer and its rate."""
    info = read_wav_info(path)
    frames = read_frames(path, info, 0, info.frames)
    if not len(frames):
        raise UnsupportedAudio("no frames")
    mono = np.nan_to_num(frames.mean(axis=1), posinf=0.0, neginf=0.0)
    return mono.astype(np.float32), info.sample_rate


def _seamless(samples: np.ndarray, sample_rate: int) -> np.ndarray:
    """The end faded into the start, so a loop has no click."""
    count = min(int(_SEAM_S * sample_rate), len(samples) // 4)
    if count < 2:
        return samples
    rise = np.linspace(0.0, 1.0, count, dtype=np.float32)
    out = samples[:-count].copy()
    out[:count] = out[:count] * rise + samples[-count:] * (1.0 - rise)
    return out


class _Pipe:
    audible = True

    def __init__(self, voice: SampledPercussion, note: int) -> None:
        self._voice = voice
        self.note = note
        self.file_note = min(voice.files, key=lambda n: (abs(n - note), n))
        self.mixer_gain = voice.gain

    def _build(self) -> PcmData:
        return self._voice.data(self.file_note)

    def layers(self) -> tuple[Layer, ...]:
        rate = 2.0 ** ((self.note - self.file_note) / 12.0)
        return (Layer(("pcm", self._voice.voice_id, self.file_note), self._build, rate),)


class SampledPercussion:
    """A voice of the engine core, like ``sound.percussion.Percussion``."""

    def __init__(self, voice_id: int, name: str, set_id: str, library_root: str) -> None:
        self.voice_id = voice_id
        self.name = name
        self.kind = fixed(voice_id).key
        found = PercussionStore(Path(library_root)).files(set_id) if library_root else {}
        self.files: dict[int, Path] = {}
        peak = 0.0
        self.partial = False
        for note, path in found.items():
            try:  # read once now: a broken file is known before its key is hit
                samples, _rate = _read(path)
            except (OSError, UnsupportedAudio, ValueError, MemoryError):
                self.partial = True
                continue
            self.files[note] = path
            peak = max(peak, float(np.abs(samples).max()))
        if not self.files:
            raise PercussionSetError(set_id)
        self.gain = SAMPLE_LEVELS[self.kind] / max(peak, _QUIETEST_PEAK)
        self._cache: dict[int, _Pipe] = {}

    def pipe(self, note: int) -> _Pipe:
        pipe = self._cache.get(note)
        if pipe is None:
            pipe = self._cache[note] = _Pipe(self, note)
        return pipe

    def data(self, file_note: int) -> PcmData:
        """Read when the engine asks: it copies the buffer, so none is kept. A
        file gone since loading gives silence."""
        loop = self.kind in _LOOPS
        try:
            samples, rate = _read(self.files[file_note])
        except (OSError, UnsupportedAudio, ValueError, MemoryError):
            samples, rate = np.zeros(64, np.float32), 48000
        if loop:
            samples = _seamless(samples, rate)
        return PcmData(samples, rate, loop, _RELEASE_MS.get(self.kind), self.voice_id)

    def set_sample_rate(self, rate: int) -> None:
        pass  # a layer's rate is a pitch ratio

    def set_tuning(self, tuning) -> None:
        pass  # the files' own pitch is unknown: they play as recorded

    def update(self, **_ignored) -> None:
        pass
