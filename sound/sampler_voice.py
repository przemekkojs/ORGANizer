"""Sampler-mode voices: the same surface the core uses on ``sound.voice.Voice``."""
from __future__ import annotations

from dataclasses import dataclass

from sound.protocol import VoiceSample
from sound.sample_pitch import layer_gain, playback_rate
from sound.samples import SourceRef
from sound.sources import Layer
from sound.tuning import Tuning
from voicelib.pitch import SourceTuning


@dataclass(frozen=True)
class LoadedLayer:
    source_id: int
    file_rate: int
    sounding_note: int | None
    gain_db: float
    retune_cents: float = 0.0


@dataclass(frozen=True)
class LoadedVoice:
    keys: dict[int, tuple[LoadedLayer, ...]]
    source_tuning: SourceTuning


class SampledPipe:
    mixer_gain = 1.0  # the core passes this instead of DEFAULT_GAIN

    def __init__(self, note: int, layers: tuple[Layer, ...]) -> None:
        self.note = note
        self._layers = tuple(layers)
        self.audible = bool(self._layers)

    def layers(self) -> tuple[Layer, ...]:
        return self._layers


class SamplerVoice:
    def __init__(self, voice_id: int, name: str, loaded: LoadedVoice, sample: VoiceSample,
                 sample_rate: int, tuning: Tuning) -> None:
        self.voice_id = voice_id
        self.name = name
        self.loaded = loaded
        self.sample = sample
        self.sample_rate = sample_rate
        self.tuning = tuning
        self._cache: dict[int, SampledPipe] = {}

    def pipe(self, note: int) -> SampledPipe:
        pipe = self._cache.get(note)
        if pipe is None:
            volume_db, cents = next(((db, ct) for n, db, ct in self.sample.notes
                                     if n == note), (0.0, 0.0))
            layers = []
            for layer in self.loaded.keys.get(note, ()):
                sid = layer.source_id
                layers.append(Layer(
                    ("sample", sid), lambda sid=sid: SourceRef(sid),
                    playback_rate(layer.sounding_note, layer.file_rate, self.sample_rate,
                                  self.loaded.source_tuning, self.tuning,
                                  self.sample.cents + cents + layer.retune_cents),
                    layer_gain(layer.gain_db, self.sample.volume_db + volume_db), 0.0,
                    float(self.sample.release_ms or 0)))
            pipe = self._cache[note] = SampledPipe(note, tuple(layers))
        return pipe

    def make_pipes(self, notes=range(0, 128)):
        return {n: self.pipe(n) for n in notes}

    def set_sample_rate(self, rate: int) -> None:
        self.sample_rate = rate
        self._cache.clear()

    def set_tuning(self, tuning: Tuning) -> None:
        self.tuning = tuning
        self._cache.clear()

    def set_adjust(self, sample: VoiceSample) -> None:
        """New volume, tuning, release limit or key offsets of the same library voice."""
        self.sample = sample
        self._cache.clear()

    def update(self, **_ignored) -> None:
        """Name, type and footage do not change a sampled voice."""


class SilentVoice:
    """A sampler-mode voice with no playable samples."""

    def __init__(self, voice_id: int = 0, name: str = "") -> None:
        self.voice_id = voice_id
        self.name = name

    def pipe(self, note: int) -> SampledPipe:
        return SampledPipe(note, ())

    def make_pipes(self, notes=range(0, 128)):
        return {n: self.pipe(n) for n in notes}

    def set_sample_rate(self, rate: int) -> None:
        pass

    def set_tuning(self, tuning: Tuning) -> None:
        pass

    def set_adjust(self, sample: VoiceSample) -> None:
        pass

    def update(self, **_ignored) -> None:
        pass
