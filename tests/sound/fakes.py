"""Test doubles for the sound package."""
from __future__ import annotations

import numpy as np

from sound.mixer import DEFAULT_GAIN


class RecordingMixer:
    """Records calls and tracks which keys sound, without any audio."""

    def __init__(self, sample_rate: int, max_polyphony: int):
        self.sample_rate = sample_rate
        self.max_polyphony = max_polyphony
        self.master = 1.0
        self.calls: list[tuple] = []
        self.sounding: dict = {}

    def note_on(self, key, pipe, gain: float = DEFAULT_GAIN) -> None:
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


class FakeAudioBackend:
    """Audio backend without a device: tests pull buffers via ``callback``."""

    def __init__(self, fail_on_open: BaseException | None = None,
                 devices: tuple[str, ...] = ("Fake Output",)):
        self.fail_on_open = fail_on_open
        self.devices = list(devices)
        self.opens: list[tuple] = []
        self.closes = 0
        self.callback = None
        self.is_open = False
        self.last_exclusive = None

    def open(self, device, sample_rate, buffer_size, callback, exclusive=False) -> None:
        if self.fail_on_open is not None:
            raise self.fail_on_open
        self.last_exclusive = exclusive
        self.opens.append((device, sample_rate, buffer_size))
        self.callback = callback
        self.is_open = True

    def close(self) -> None:
        if self.is_open:
            self.closes += 1
        self.is_open = False
        self.callback = None

    def list_devices(self) -> list[str]:
        return list(self.devices)


def make_fake_backend() -> FakeAudioBackend:
    """Module-level backend factory, importable in a spawned process."""
    return FakeAudioBackend()
