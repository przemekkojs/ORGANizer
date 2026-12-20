"""Optuna fit of one stop type's steady-state spectrum to its recordings."""
from __future__ import annotations

import dataclasses
import multiprocessing as mp
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from sound.synth.voicing import VOICINGS, SpectrumParams, TypeVoicing
from tools.voice_fit.measure import steady_signal
from tools.voice_fit.metric import avg_spectrum, fit_gain, objective, spectral_convergence
from tools.voice_fit.render import a4_for, analysis_f0, mixture_installed, render_note
from tools.voice_fit.samples import HOLDOUT, discover, load_sample, split_octaves
from tools.voice_fit.space import suggest, suggest_attack

HOLD_S = 2.0  # rendered note length; the analysed part is 0.5 s .. 2.0 s
REF_S = 1.5   # the recording is cut to the same length
PLATEAU_HOLDOUT_SC = 0.35
PLATEAU_GAP = 0.15
EARLY_WINDOW = 30
EARLY_TOL = 0.01
ATTACK_EARLY_TOL = 0.1  # dB


@dataclass
class FitResult:
    train_sc: dict[int, float]
    holdout_sc: dict[int, float]
    best: TypeVoicing
    gain_db: float
    plateau: bool
    voice_type: str = ""
    trials: int = 0
    skipped: dict[int, str] = field(default_factory=dict)
    shape_sc: dict[int, float] = field(default_factory=dict)  # per-note gain instead of one per type


class EarlyStop:
    """Stop the study when the best value improved by less than ``tol`` over the last ``window`` trials."""

    def __init__(self, window: int = EARLY_WINDOW, tol: float = EARLY_TOL) -> None:
        self.window, self.tol = window, tol

    def __call__(self, study, trial) -> None:
        import optuna
        done = sorted((t for t in study.trials if t.state == optuna.trial.TrialState.COMPLETE),
                      key=lambda t: t.number)
        if len(done) <= self.window:
            return
        before = min(t.value for t in done[:-self.window])
        now = min(t.value for t in done)
        if before - now < self.tol:
            study.stop()


class Evaluator:
    """Reference spectra of one type and the scoring of candidate voicings against them."""

    def __init__(self, root: Path, voice_type: str, holdout=HOLDOUT) -> None:
        self.voice_type = voice_type
        self.skipped: dict[int, str] = {}
        samples = []
        for path in discover(Path(root), voice_type):
            midi = int(path.name[:3])
            try:
                s = load_sample(path, voice_type)
                a4_for(s)
            except ValueError as exc:
                self.skipped[midi] = str(exc)
                continue
            samples.append(s)
        if not samples:
            raise ValueError(f"no usable samples for {voice_type} under {root}")
        self.train, self.held = split_octaves(samples, holdout)
        if not self.train:
            raise ValueError(f"every {voice_type} sample is held out")
        self.refs = {s.midi: avg_spectrum(steady_signal(s)[: int(REF_S * s.rate)], s.rate, analysis_f0(s)) for s in samples}

    mix: tuple[float, float] | None = None  # (MIX_TOP_HZ, RANK_FALL_DB) for the mixture stage

    def synth(self, candidate: TypeVoicing, samples) -> dict[int, np.ndarray]:
        def one(s):
            if self.mix is None:
                return render_note(s, candidate, HOLD_S)
            with mixture_installed(*self.mix):
                return render_note(s, candidate, HOLD_S)
        return {s.midi: avg_spectrum(one(s), s.rate, analysis_f0(s)) for s in samples}

    def gain(self, syn: dict[int, np.ndarray]) -> float:
        return fit_gain([self.refs[m] for m in syn], [syn[m] for m in syn])

    def train_score(self, candidate: TypeVoicing) -> tuple[float, float]:
        syn = self.synth(candidate, self.train)
        gain_db = self.gain(syn)
        g = 10.0 ** (gain_db / 20.0)
        return float(np.mean([objective(self.refs[m], g * y) for m, y in syn.items()])), gain_db

    def shape_only(self, candidate: TypeVoicing) -> dict[int, float]:
        """SC with a gain per note: what is left when recording level differences are ignored."""
        out = {}
        for samples in (self.train, self.held):
            for m, y in self.synth(candidate, samples).items():
                g = 10.0 ** (fit_gain([self.refs[m]], [y]) / 20.0)
                out[m] = spectral_convergence(self.refs[m], g * y)
        return out

    def final(self, candidate: TypeVoicing) -> tuple[dict[int, float], dict[int, float], float]:
        syn_train = self.synth(candidate, self.train)
        gain_db = self.gain(syn_train)
        g = 10.0 ** (gain_db / 20.0)
        train = {m: spectral_convergence(self.refs[m], g * y) for m, y in syn_train.items()}
        held = {m: spectral_convergence(self.refs[m], g * y) for m, y in self.synth(candidate, self.held).items()}
        return train, held, gain_db


def _worker(kind: str, root: str, voice_type: str, name: str, storage: str, seed: int, trials: int,
            params: SpectrumParams) -> None:
    import optuna
    optuna.logging.set_verbosity(optuna.logging.WARNING)
    base = dataclasses.replace(VOICINGS[voice_type], params=params)
    if kind in ("steady", "mixture"):
        evaluator = Evaluator(Path(root), voice_type)

        def run(trial):
            if kind == "mixture":
                evaluator.mix = (trial.suggest_float("mix_top_hz", 2500.0, 10000.0),
                                 trial.suggest_float("rank_fall_db", 0.0, 3.0))
            score, gain_db = evaluator.train_score(suggest(trial, voice_type, base))
            trial.set_user_attr("gain_db", gain_db)
            return score
        stop = EarlyStop()
    else:
        from tools.voice_fit.attack import AttackEvaluator
        attack = AttackEvaluator(Path(root), voice_type, base)

        def run(trial):
            return attack.distance(suggest_attack(trial, base))
        stop = EarlyStop(tol=ATTACK_EARLY_TOL)

    sampler = optuna.samplers.TPESampler(seed=seed, multivariate=True)
    study = optuna.load_study(study_name=name, storage=storage, sampler=sampler)
    study.optimize(run, callbacks=[
        optuna.study.MaxTrialsCallback(trials, states=(optuna.trial.TrialState.COMPLETE,)), stop])


def _run_study(kind: str, root: Path, voice_type: str, trials: int, jobs: int, out: Path, seed: int,
               params: SpectrumParams):
    import optuna
    optuna.logging.set_verbosity(optuna.logging.WARNING)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    name = f"{voice_type}-{kind}"
    db = out / (name + ".db")
    for n in range(100):  # every run starts a fresh study: old trials belong to other data or constants
        try:
            db.unlink(missing_ok=True)
            break
        except PermissionError:  # a study object of an earlier run still holds the file
            db = out / f"{name}-{n + 2}.db"
    storage = f"sqlite:///{db.as_posix()}"
    optuna.create_study(study_name=name, storage=storage, direction="minimize")
    args = [(kind, str(root), voice_type, name, storage, seed + i, trials, params) for i in range(max(1, jobs))]
    if jobs <= 1:
        _worker(*args[0])
    else:
        with mp.get_context("spawn").Pool(jobs) as pool:
            pool.starmap(_worker, args)
    return optuna.load_study(study_name=name, storage=storage)


def fit_type(samples_root: Path, voice_type: str, trials: int, jobs: int, out: Path, seed: int = 1) -> FitResult:
    import optuna
    base = VOICINGS[voice_type]
    study = _run_study("steady", samples_root, voice_type, trials, jobs, out, seed, base.params)
    best = suggest(optuna.trial.FixedTrial(study.best_trial.params), voice_type, base)
    evaluator = Evaluator(Path(samples_root), voice_type)
    train, held, gain_db = evaluator.final(best)
    mean_train = float(np.mean(list(train.values())))
    mean_held = float(np.mean(list(held.values()))) if held else mean_train
    plateau = mean_held > PLATEAU_HOLDOUT_SC or mean_held - mean_train > PLATEAU_GAP
    done = [t for t in study.trials if t.state == optuna.trial.TrialState.COMPLETE]
    return FitResult(train, held, best, gain_db, plateau, voice_type, len(done), evaluator.skipped,
                     evaluator.shape_only(best))


def fit_attack(samples_root: Path, voice_type: str, steady: TypeVoicing, trials: int, jobs: int,
               out: Path, seed: int = 1) -> TypeVoicing:
    """Fit the attack constants with the steady spectrum of ``steady`` frozen."""
    import optuna
    base = dataclasses.replace(VOICINGS[voice_type], params=steady.params)
    study = _run_study("attack", samples_root, voice_type, trials, jobs, out, seed, steady.params)
    return suggest_attack(optuna.trial.FixedTrial(study.best_trial.params), base)
