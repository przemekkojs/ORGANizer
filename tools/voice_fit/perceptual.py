"""Perceptual scoring of a candidate voicing against recordings, per register (numpy)."""
from __future__ import annotations

import contextlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from sound.synth.voicing import LEVEL_KNOTS, TypeVoicing
from tools.voice_fit.distance import Scales, neighbour_scales, primary, secondary
from tools.voice_fit.features import Features, average, extract, interharmonic_db
from tools.voice_fit.measure import steady_signal
from tools.voice_fit.render import a4_for, analysis_f0, mixture_installed, render_note
from tools.voice_fit.samples import PERCEPTUAL_HOLDOUT, Sample, discover, load_sample, split_octaves

HOLD_S = 2.0   # rendered note length; the analysed part is 0.5 s .. 2.0 s
REF_S = 1.5    # the recording is cut to the same length
WINDOW = 6     # semitones either side of a register knot
NOISE_TOLERANCE_DB = 1.0
NOISE_PENALTY = 0.5   # score units per dB above the tolerance
ROUGHNESS_TOLERANCE_OCT = 0.5  # second difference of the cutoff curve between neighbouring knots
ROUGHNESS_PENALTY = 0.1        # score units per octave above the tolerance
SILENT_PENALTY = 10.0
SILENT_RMS = 1e-7

_METRICS: dict[str, Callable[[Features, Features, Scales], float]] = {"primary": primary, "secondary": secondary}


def cutoff_roughness(curve: tuple[float, ...]) -> float:
    """Octaves by which the low-pass curve bends from knot to knot beyond the tolerance; a steady trend costs nothing."""
    if len(curve) < 3:
        return 0.0
    bends = np.abs(np.diff(np.log2(curve), 2))
    return float(np.maximum(bends - ROUGHNESS_TOLERANCE_OCT, 0.0).sum())


@dataclass(frozen=True)
class _Knot:
    knot: int
    reference: Features
    synth: Features
    reference_floor: float
    synth_floor: float
    silent: bool


class PerceptualEvaluator:
    """Reference features of one stop type and the scoring of candidate voicings against them."""

    mix: tuple[float, float] | None = None  # (MIX_TOP_HZ, RANK_FALL_DB) for the mixture stage

    def __init__(self, root: Path, voice_type: str, holdout=PERCEPTUAL_HOLDOUT, step: int = 3) -> None:
        self.voice_type = voice_type
        self.step = max(1, step)
        samples = []
        for path in discover(Path(root), voice_type):
            try:
                s = load_sample(path, voice_type)
                a4_for(s)
            except ValueError:
                continue
            samples.append(s)
        if not samples:
            raise ValueError(f"no usable samples for {voice_type} under {root}")
        self.train, self.held = split_octaves(samples, holdout)
        if not self.train:
            raise ValueError(f"every {voice_type} sample is held out")
        self.mix_layout = None
        if voice_type == "mixture":
            from tools.voice_fit.mixture_fit import read_layout
            self.mix_layout = read_layout(Path(root) / "mixture")
        self.scales = neighbour_scales(samples)
        self._reference: dict[int, Features] = {}
        self._reference_floor: dict[int, float] = {}
        for s in samples:
            x = steady_signal(s)[: int(REF_S * s.rate)]
            self._reference[s.midi] = extract(x, s.rate)
            self._reference_floor[s.midi] = interharmonic_db(x, s.rate, analysis_f0(s))
        if not self.knots("train"):
            raise ValueError(f"no register of {voice_type} has two training notes within {WINDOW} semitones")

    def knots(self, split: str = "train") -> dict[int, list[Sample]]:
        """Register knot -> the notes of ``split`` within +-``WINDOW`` semitones (knots with fewer than 2 are dropped)."""
        pool = {"train": self.train, "held": self.held}[split]
        out = {}
        for k in LEVEL_KNOTS:
            near = [s for s in pool if abs(s.midi - k) <= WINDOW]
            if len(near) >= 2:
                out[k] = near
        return out

    def _render(self, sample: Sample, candidate: TypeVoicing) -> np.ndarray:
        with (mixture_installed(*self.mix) if self.mix is not None else contextlib.nullcontext()):
            return render_note(sample, candidate, HOLD_S, self.mix_layout, clean=False)

    def _evaluate(self, candidate: TypeVoicing, split: str) -> list[_Knot]:
        out = []
        for k, notes in self.knots(split).items():
            used = notes[:: self.step]
            if len(used) < 2:
                used = notes[:2]
            synth, floors, silent = [], [], False
            for s in used:
                x = self._render(s, candidate)
                silent = silent or float(np.sqrt(np.mean(x * x))) < SILENT_RMS
                synth.append(extract(x, s.rate))
                floors.append(interharmonic_db(x, s.rate, analysis_f0(s)))
            out.append(_Knot(k, average([self._reference[s.midi] for s in used]), average(synth),
                             float(np.mean([self._reference_floor[s.midi] for s in used])),
                             float(np.mean(floors)), silent))
        return out

    def _score(self, knots: list[_Knot], metric: str) -> float:
        distance = _METRICS[metric]
        return float(np.mean([distance(k.reference, k.synth, self.scales) + (SILENT_PENALTY if k.silent else 0.0)
                              for k in knots]))

    @staticmethod
    def _excess(knots: list[_Knot]) -> float:
        return max(0.0, max(k.synth_floor - k.reference_floor for k in knots))

    def score(self, candidate: TypeVoicing, split: str = "train", metric: str = "primary") -> float:
        return self._score(self._evaluate(candidate, split), metric)

    def scores(self, candidate: TypeVoicing, split: str = "train") -> dict[str, float]:
        """Both metrics and the noise excess of ``candidate`` from one set of renders."""
        knots = self._evaluate(candidate, split)
        return {"primary": self._score(knots, "primary"), "secondary": self._score(knots, "secondary"),
                "noise_excess_db": self._excess(knots)}

    def noise_excess_db(self, candidate: TypeVoicing, split: str = "train") -> float:
        """Largest per-register excess (dB) of the synth's inter-harmonic floor over the recordings'."""
        return self._excess(self._evaluate(candidate, split))

    def objective(self, candidate: TypeVoicing) -> float:
        """What the study minimises: the training score plus penalties for extra noise and a jagged cutoff curve."""
        knots = self._evaluate(candidate, "train")
        return (self._score(knots, "primary") + NOISE_PENALTY * max(0.0, self._excess(knots) - NOISE_TOLERANCE_DB)
                + ROUGHNESS_PENALTY * cutoff_roughness(candidate.params.cutoff_curve_hz))
