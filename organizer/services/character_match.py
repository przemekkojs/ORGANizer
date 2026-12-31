"""Match a synth stop to a sample set: fit each reference voice, then combine.

No analysis of its own: every reference goes through the Fit process as its own
type and footage, so its correction says how the set differs from the synth.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from statistics import fmean

from PySide6.QtCore import QObject, Signal

from organizer.services.fit_session import FitSession
from sound.fit.protocol import FitRequest, FitResult
from sound.synth import balance
from sound.synth.fit_data import Correction, clean_correction
from sound.synth.params import PARAM_SPECS
from sound.tuning import parse_footage

_MEASURED = ("volume_db", "noise", "attack")
_STEPS = 1000  # progress steps of one reference


@dataclass(frozen=True)
class Reference:
    label: str            # the profile voice, for messages
    request: FitRequest
    volume_db: float = 0.0  # its hand voicing (SampleVoiceRef.volume_db)


def combine(results: Sequence[FitResult], strength: int) -> tuple[Correction, dict[str, float]]:
    """The mean of the fits, moved from the synth's defaults by ``strength`` percent."""
    share = max(0, min(100, int(strength))) / 100.0
    rows = zip(*(result.correction for result in results))
    correction = clean_correction(tuple(
        tuple(fmean(values) * share for values in zip(*row)) for row in rows))
    measured = {}
    for name in _MEASURED:
        spec = PARAM_SPECS[name]
        mean = fmean(getattr(result, name) for result in results)
        value = spec.default + (mean - spec.default) * share
        measured[name] = round(min(spec.maximum, max(spec.minimum, value)), 3)
    return correction, measured


class CharacterMatch(QObject):
    """Runs one `FitSession` request after another; nothing is kept of a failed run."""

    progress = Signal(int, int)
    done = Signal(object, object)  # correction, measured parameters
    failed = Signal(str)

    def __init__(self, session: FitSession | None = None, parent=None) -> None:
        super().__init__(parent)
        self.session = session or FitSession(parent=self)
        self.session.progress.connect(self._on_progress)
        self.session.done.connect(self._on_done)
        self.session.failed.connect(self._on_failed)
        self._references: list[Reference] = []
        self._results: list[FitResult] = []
        self._strength = 100
        self._target: tuple[str, str | None] | None = None

    @property
    def busy(self) -> bool:
        return bool(self._references)

    def start(self, references: Sequence[Reference], strength: int,
              target: tuple[str, str | None] | None = None) -> None:
        """``target`` is the (type, footage) of the stop being matched."""
        self.cancel()
        if not references:
            return
        self._references = list(references)
        self._strength = strength
        self._target = target
        self._next()

    def cancel(self) -> None:
        """Stop the running fit and forget the finished ones; no signal follows."""
        self._references, self._results = [], []
        self.session.cancel()

    def _next(self) -> None:
        self.session.start(self._references[len(self._results)].request)

    def _emit_progress(self, part: int) -> None:
        self.progress.emit(len(self._results) * _STEPS + part, len(self._references) * _STEPS)

    def _on_progress(self, done: int, total: int) -> None:
        if self._references and total > 0:
            self._emit_progress(min(_STEPS, done * _STEPS // total))

    def _on_done(self, result: FitResult) -> None:
        if not self._references:
            return
        reference = self._references[len(self._results)]
        self._results.append(replace(result, volume_db=result.volume_db + reference.volume_db,
                                     correction=self._for_target(result.correction, reference)))
        if len(self._results) < len(self._references):
            self._emit_progress(0)
            self._next()
            return
        correction, measured = combine(self._results, self._strength)
        self._references, self._results = [], []
        self.done.emit(correction, measured)

    def _for_target(self, correction: Correction, reference: Reference) -> Correction:
        """The reference's correction at the matched stop's pitch. A mixture's ranks
        have no one pitch, so it is taken as it is."""
        request = reference.request
        if self._target is None or "mixture" in (request.voice_type, self._target[0]):
            return correction
        return balance.rebase(correction, parse_footage(request.footage),
                              parse_footage(self._target[1]))

    def _on_failed(self, message: str) -> None:
        if not self._references:
            return
        label = self._references[len(self._results)].label
        self._references, self._results = [], []
        self.failed.emit(f"{label}: {message}")
