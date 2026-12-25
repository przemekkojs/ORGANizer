"""A voice's fit to recorded pipes (Qt-free)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import edition
from organizer.models.synth_data import clean_correction, clean_overrides

if TYPE_CHECKING:
    from sound.synth.fit_data import Correction

# The correction carries the spectrum, so the sliders that shape it go to neutral.
NEUTRAL_PARAMS = {"brightness": 0.5, "aggression": 0.5, "quint": 0.0, "nasal": 0.0,
                  "progression": 0.0}


def applied_overrides(voice) -> dict:
    """The stored hand parameters this edition plays and edits: without `fit` a
    fitted voice uses the ones from before the fit."""
    if voice.fit is not None and not edition.FIT:
        return voice.fit.previous
    return voice.synth


@dataclass(frozen=True)
class VoiceFit:
    correction: Correction
    previous: dict[str, float] = field(default_factory=dict)  # Voice.synth before the first fit
    source: str = ""  # library voice name, for the UI

    def to_dict(self) -> dict:
        return {"correction": [list(row) for row in self.correction],
                "previous": dict(self.previous), "source": self.source}


def read_voice_fit(value) -> VoiceFit | None:
    """A saved fit; ``None`` for a missing or invalid one (never raises)."""
    if not isinstance(value, dict):
        return None
    correction = clean_correction(value.get("correction"))
    if correction is None:
        return None
    source = value.get("source")
    return VoiceFit(correction, clean_overrides(value.get("previous")),
                    source if isinstance(source, str) else "")
