"""A mirror voice: a base pipe plus lazily derived pipes per note."""
from __future__ import annotations

from fractions import Fraction

from sound.pipes import PIPE_CLASSES, FluePrincipalPipe, VirtualPipe
from sound.tuning import EQUAL_440, Tuning

_UNSET = object()


class Voice:
    def __init__(self, voice_id: int, name: str, voice_type: str,
                 footage: Fraction | None, sample_rate: int, base_note: int = 60,
                 tuning: Tuning = EQUAL_440):
        self.voice_id = voice_id
        self.name = name
        self.voice_type = voice_type
        self.footage = footage
        self.sample_rate = sample_rate
        self.base_note = base_note
        self.tuning = tuning
        self._cache: dict[int, VirtualPipe] = {}
        self.base_pipe = self._build(base_note, None)

    def _build(self, note: int, params: dict | None) -> VirtualPipe:
        cls = PIPE_CLASSES.get(self.voice_type, FluePrincipalPipe)
        return cls(note, self.footage, self.sample_rate, params, self.tuning,
                   voice_id=self.voice_id)

    def _rebuild_base(self) -> None:
        params = getattr(self, "base_pipe", None) and self.base_pipe.params
        self.base_pipe = self._build(self.base_note, params)
        self._cache.clear()

    def make_pipes(self, notes: range = range(0, 128)) -> dict[int, VirtualPipe]:
        return {n: self.pipe(n) for n in notes}

    def pipe(self, note: int) -> VirtualPipe:
        p = self._cache.get(note)
        if p is None:
            p = self._build(note, self.base_pipe.params)
            self._cache[note] = p
        return p

    def update(self, name=_UNSET, voice_type=_UNSET, footage=_UNSET) -> None:
        if name is not _UNSET:
            self.name = name
        if voice_type is not _UNSET:
            self.voice_type = voice_type
        if footage is not _UNSET:
            self.footage = footage
        self._rebuild_base()

    def set_tuning(self, tuning: Tuning) -> None:
        self.tuning = tuning
        self._rebuild_base()

    def set_sample_rate(self, rate: int) -> None:
        self.sample_rate = rate
        self._rebuild_base()
