"""A mirror voice: its type, footage and synth parameters, and lazily built pipes."""
from __future__ import annotations

from collections.abc import Mapping
from fractions import Fraction

from sound.synth import mixture
from sound.synth.fit_data import Correction
from sound.synth.params import BUILT_PARAMS, choruses_for, clean_params
from sound.synth.pipe import SynthPipe
from sound.tuning import EQUAL_440, Tuning

_UNSET = object()


class Voice:
    def __init__(self, voice_id: int, name: str, voice_type: str,
                 footage: Fraction | None, sample_rate: int, base_note: int = 60,
                 tuning: Tuning = EQUAL_440, synth: Mapping[str, float] | None = None,
                 correction: Correction | None = None):
        self.correction = correction
        self.voice_id = voice_id
        self.name = name
        self.voice_type = voice_type
        self.footage = footage
        self.sample_rate = sample_rate
        self.base_note = base_note
        self.tuning = tuning
        self.synth: dict[str, float] = clean_params(synth or {})
        self.choruses = choruses_for(footage, self.synth)
        self.ranks: tuple = ()  # hand set; () = from the name
        self.repeats: bool | None = None
        self._cache: dict[int, SynthPipe] = {}

    def _mixture(self) -> tuple:
        """(ranks, repeats) a mixture plays."""
        count = int(self.synth.get("choruses", 0) or 0) or None
        return (tuple(self.ranks) or mixture.default_ranks(self.name, self.footage, count),
                mixture.default_repeats(self.name) if self.repeats is None else self.repeats)

    def set_ranks(self, name: str, ranks, repeats: bool | None) -> bool:
        """``True`` when a mixture's pipes must be rebuilt."""
        before = self._mixture()
        self.name, self.ranks, self.repeats = name, tuple(ranks), repeats
        if self.voice_type != "mixture" or self._mixture() == before:
            return False
        self._cache.clear()
        return True

    def make_pipes(self, notes: range = range(0, 128)) -> dict[int, SynthPipe]:
        return {n: self.pipe(n) for n in notes}

    def pipe(self, note: int) -> SynthPipe:
        p = self._cache.get(note)
        if p is None:
            ranks, repeats = (self._mixture() if self.voice_type == "mixture"
                              else (None, True))
            p = self._cache[note] = SynthPipe(
                self.voice_id, self.voice_type, self.footage, note, self.tuning,
                self.sample_rate, self.choruses, self.synth, self.correction,
                ranks, repeats)
        return p

    def update(self, name=_UNSET, voice_type=_UNSET, footage=_UNSET) -> None:
        if name is not _UNSET:
            self.name = name
        if voice_type is not _UNSET:
            self.voice_type = voice_type
        if footage is not _UNSET:
            self.footage = footage
        self.choruses = choruses_for(self.footage, self.synth)
        self._cache.clear()

    def set_synth(self, params: Mapping[str, float] | None) -> bool:
        """Store the parameters; ``True`` when the pipes must be rebuilt (a built-in
        parameter or a mixture's chorus count changed). The others are live."""
        built = [self.synth.get(k) for k in BUILT_PARAMS]
        before = self._mixture()
        self.synth = clean_params(params or {})
        retimbred = built != [self.synth.get(k) for k in BUILT_PARAMS]
        choruses = choruses_for(self.footage, self.synth)
        self.choruses = choruses
        rebuild = retimbred or (self.voice_type == "mixture" and self._mixture() != before)
        if rebuild:
            self._cache.clear()
        return rebuild

    def set_correction(self, correction: Correction | None) -> bool:
        """``True`` when the harmonic correction changed: the pipes are rebuilt."""
        if correction == self.correction:
            return False
        self.correction = correction
        self._cache.clear()
        return True

    def set_tuning(self, tuning: Tuning) -> None:
        self.tuning = tuning
        self._cache.clear()

    def set_sample_rate(self, rate: int) -> None:
        self.sample_rate = rate
        self._cache.clear()
