"""Optional mixture stage: fits MIX_TOP_HZ, RANK_FALL_DB and the spectrum against a confirmed rank ladder."""
from __future__ import annotations

import sys
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

import numpy as np
import optuna

from sound.core import parse_footage
from sound.synth import mixture
from sound.synth.voicing import VOICINGS
from tools.voice_fit.fit import (PLATEAU_GAP, PLATEAU_HOLDOUT_SC, Evaluator, FitResult, _run_study, fit_perceptual)
from tools.voice_fit.measure import mixture_ratios
from tools.voice_fit.samples import discover, load_sample
from tools.voice_fit.space import suggest

LADDER_FILE = "ladder.txt"


@dataclass
class MixtureFit:
    result: FitResult
    mix_top_hz: float
    rank_fall_db: float
    unsupported: tuple[float, ...]  # ranks (harmonic numbers of the 8' key) the engine's LADDER cannot play


def read_ladder(folder: Path) -> tuple[float, ...] | None:
    """Rank footages in feet, one per line (``3``, ``1.6``, ``1 3/5``; ``#`` comments); None without the file."""
    path = Path(folder) / LADDER_FILE
    if not path.exists():
        return None
    out = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        text = raw.split("#")[0].strip()
        if not text:
            continue
        footage = parse_footage(text)
        if footage is None or footage <= 0:
            raise ValueError(f"{path.name}: cannot read footage {raw!r}")
        out.append(float(footage))
    if not out:
        raise ValueError(f"{path.name} lists no ranks")
    return tuple(out)


def read_layout(folder: Path) -> tuple[str, int] | None:
    """(footage text of the lowest rank, number of ranks) from ladder.txt; None without the file."""
    path = Path(folder) / LADDER_FILE
    if not path.exists():
        return None
    texts = [t for t in (line.split("#")[0].strip() for line in path.read_text(encoding="utf-8").splitlines()) if t]
    if not texts:
        return None
    return texts[0], min(len(texts), 6)


def ladder_mismatch(ladder: tuple[float, ...]) -> str | None:
    """Text when the engine's consecutive-rank composition at the lowest key differs from ``ladder``."""
    wanted = sorted(round(8.0 / f, 2) for f in ladder)
    from tools.voice_fit.render import formula_only
    with formula_only():  # the formula, not the BREAKS table
        got = mixture.composition(36, Fraction(ladder[0]).limit_denominator(12), min(len(ladder), 6))
    if [round(float(g), 2) for g in got] != wanted:
        return f"ladder.txt asks for harmonics {wanted} but the engine plays {list(got)} on the lowest keys"
    return None


def unsupported_ranks(ladder: tuple[float, ...]) -> tuple[float, ...]:
    """Harmonic numbers (8 / footage) that are not on the engine's fixed mixture ladder."""
    return tuple(h for h in (round(8.0 / f, 3) for f in ladder) if min(abs(h - n) for n in mixture.LADDER) > 0.02)


def fit_mixture(samples_root: Path, trials: int, jobs: int, out: Path, seed: int = 1,
                metric: str = "perceptual") -> MixtureFit:
    folder = Path(samples_root) / "mixture"
    ladder = read_ladder(folder)
    if ladder is None:
        lines = []
        for path in discover(Path(samples_root), "mixture")[::10]:
            try:
                lines.append(f"  note {int(path.name[:3])}: " + ", ".join(f"{r:.3f}" for r in mixture_ratios(load_sample(path, "mixture"))))
            except ValueError as exc:
                lines.append(f"  note {int(path.name[:3])}: {exc}")
        raise SystemExit(
            f"mixture stage needs {folder / LADDER_FILE} (one rank footage per line, e.g. 3, 2, 1 3/5).\n"
            "Measured peak frequency ratios to the lowest peak:\n" + "\n".join(lines))
    note = ladder_mismatch(ladder)
    if note:
        print(f"warning: {note} (the engine plays consecutive ranks of mixture.LADDER)", file=sys.stderr)
    unsupported = unsupported_ranks(ladder)
    if unsupported:
        print(f"warning: the engine ladder cannot play ranks {unsupported} (harmonics of the 8' key)", file=sys.stderr)
    if metric == "perceptual":
        result = fit_perceptual(samples_root, "mixture", trials, jobs, out, seed, mixture_stage=True)
        return MixtureFit(result, result.mix[0], result.mix[1], unsupported)
    base = VOICINGS["mixture"]
    study = _run_study("mixture", samples_root, "mixture", trials, jobs, out, seed, base.params)
    best = suggest(optuna.trial.FixedTrial(study.best_trial.params), "mixture", base)
    evaluator = Evaluator(Path(samples_root), "mixture")
    evaluator.mix = (study.best_trial.params["mix_top_hz"], study.best_trial.params["rank_fall_db"])
    train, held, gain_db, levels = evaluator.final(best)
    mean_train = float(np.mean(list(train.values())))
    mean_held = float(np.mean(list(held.values()))) if held else mean_train
    plateau = mean_held > PLATEAU_HOLDOUT_SC or mean_held - mean_train > PLATEAU_GAP
    done = [t for t in study.trials if t.state == optuna.trial.TrialState.COMPLETE]
    result = FitResult(train, held, best, gain_db, plateau, "mixture", len(done), evaluator.skipped,
                       evaluator.shape_only(best), levels)
    return MixtureFit(result, evaluator.mix[0], evaluator.mix[1], unsupported)
