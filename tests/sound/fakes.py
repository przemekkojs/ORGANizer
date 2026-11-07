"""Test doubles for the sound package."""
from __future__ import annotations

import numpy as np


class RecordingMixer:
    """Records calls and tracks which keys sound, without any audio."""

    def __init__(self, sample_rate: int, max_polyphony: int):
        self.sample_rate = sample_rate
        self.max_polyphony = max_polyphony
        self.master = 1.0
        self.calls: list[tuple] = []
        self.sounding: dict = {}

    def note_on(self, key, pipe, gain: float = 0.15) -> None:
        self.calls.append(("on", key, pipe))
        self.sounding[key] = pipe

    def note_off(self, key) -> None:
        self.calls.append(("off", key))
        self.sounding.pop(key, None)

    def release_all(self) -> None:
        self.calls.append(("release_all",))
        self.sounding.clear()

    def process(self, frames: int) -> np.ndarray:
        self.calls.append(("process", frames))
        return np.zeros(frames, dtype=np.float32)

    def set_master(self, value: float) -> None:
        self.master = value

    def set_max_polyphony(self, n: int) -> None:
        self.max_polyphony = n

    def is_sounding(self, key) -> bool:
        return key in self.sounding

    def frequency(self, key) -> float:
        return self.sounding[key].frequency


class MixerFactory:
    def __init__(self):
        self.created: list[RecordingMixer] = []

    def __call__(self, sample_rate: int, max_polyphony: int) -> RecordingMixer:
        mixer = RecordingMixer(sample_rate, max_polyphony)
        self.created.append(mixer)
        return mixer

    @property
    def mixer(self) -> RecordingMixer:
        return self.created[-1]
