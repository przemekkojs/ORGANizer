"""Virtual pipe models: band-limited single-period wavetables."""
from __future__ import annotations

from fractions import Fraction

import numpy as np

from sound.sources import Layer, TableData
from sound.tuning import EQUAL_440, Tuning

TABLE_SIZE = 2048
_PEAK = 0.9
_AUDIBLE_RATIO = 0.45


def additive_table(harmonics: dict[int, float]) -> np.ndarray:
    """One period of ``sum(a * sin(n * phase))``, normalised to peak 0.9.

    Built with one inverse real FFT (a sine of amplitude ``a`` at harmonic
    ``n`` is the bin ``-1j * a * N / 2``), so even 1000 harmonics cost well
    under a millisecond. Harmonics outside ``1 .. TABLE_SIZE // 2 - 1`` are
    ignored (the pipes never produce them)."""
    spectrum = np.zeros(TABLE_SIZE // 2 + 1, dtype=np.complex128)
    for harmonic, amplitude in harmonics.items():
        if 0 < harmonic < TABLE_SIZE // 2:
            spectrum[harmonic] += -0.5j * TABLE_SIZE * amplitude
    table = np.fft.irfft(spectrum, TABLE_SIZE)
    peak = np.abs(table).max()
    if peak > 0:
        table *= _PEAK / peak
    return table.astype(np.float32)


class VirtualPipe:
    def __init__(self, note: int, footage: Fraction | None, sample_rate: int,
                 params: dict | None = None, tuning: Tuning = EQUAL_440,
                 *, voice_id: int | None = None):
        self.voice_id = voice_id
        self.note = note
        self.sample_rate = sample_rate
        self.params = dict(params or {})
        self.frequency = tuning.pipe_frequency(note, footage)
        self.audible = self.frequency < _AUDIBLE_RATIO * sample_rate

    def layers(self) -> tuple[Layer, ...]:
        # The pipe ends the key: a rebuilt pipe never reuses a stale table.
        return (Layer(("table", self.voice_id, self.note, self),
                      lambda: TableData(self.make_sound()),
                      self.frequency / self.sample_rate),)

    def _max_harmonic(self) -> int:
        # Strictly below Nyquist and representable in the table.
        limit = int(np.ceil(0.5 * self.sample_rate / self.frequency)) - 1
        return max(1, min(limit, TABLE_SIZE // 2 - 1))

    def _harmonics(self) -> dict[int, float]:
        raise NotImplementedError

    def make_sound(self) -> np.ndarray:
        if not self.audible:
            return np.zeros(0, dtype=np.float32)
        return additive_table(self._harmonics())


class FlueFlutePipe(VirtualPipe):
    def _harmonics(self):
        return {1: 1.0}


class FluePrincipalPipe(VirtualPipe):
    def _harmonics(self):
        return {n: 1.0 / n for n in range(1, self._max_harmonic() + 1)}


class FlueStringPipe(VirtualPipe):
    def _harmonics(self):
        return {n: (1.0 if n % 4 == 1 else -1.0) / (n * n)
                for n in range(1, self._max_harmonic() + 1, 2)}


class ReedPipe(VirtualPipe):
    def _harmonics(self):
        return {n: 1.0 / n for n in range(1, self._max_harmonic() + 1, 2)}


class MixturePipe(VirtualPipe):
    def _harmonics(self):
        amps = self.params.get("partials", [1.0, 0.6, 0.4])
        top = self._max_harmonic()
        return {n: a for n, a in enumerate(amps, 1) if n <= top}


PIPE_CLASSES: dict[str, type[VirtualPipe]] = {
    "flute": FlueFlutePipe,
    "string": FlueStringPipe,
    "principal": FluePrincipalPipe,
    "mixture": MixturePipe,
    "reed": ReedPipe,
}
