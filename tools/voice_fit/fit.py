"""Optuna fit of one stop type's steady-state spectrum to its recordings."""
from __future__ import annotations

import dataclasses
import multiprocessing as mp
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from sound.synth.voicing import LEVEL_KNOTS, VOICINGS, SpectrumParams, TypeVoicing
from tools.voice_fit.measure import steady_signal
from tools.voice_fit.guards import static_check
from tools.voice_fit.metric import avg_spectrum, fit_gain, objective, spectral_convergence
from tools.voice_fit.perceptual import PerceptualEvaluator
from tools.voice_fit.render import a4_for, analysis_f0, mixture_installed, render_note
from tools.voice_fit.samples import HOLDOUT, PERCEPTUAL_HOLDOUT, discover, load_sample, split_octaves
from sound.synth import mixture as mixture_module
from tools.voice_fit.space import baseline_params, suggest, suggest_attack, suggest_perceptual

HOLD_S = 2.0  # rendered note length; the analysed part is 0.5 s .. 2.0 s
REF_S = 1.5   # the recording is cut to the same length
PLATEAU_HOLDOUT_SC = 0.35
PLATEAU_GAP = 0.15
EARLY_WINDOW = 30
EARLY_TOL = 0.01
ATTACK_EARLY_TOL = 0.1  # dB
HARMONICS = 32
CUTOFF_MIN_HZ = 60.0
CUTOFF_MAX_HZ = 16000.0
TABLE_FLOOR = 10.0 ** (-70.0 / 20.0)  # harmonics below -70 dB of the note's peak are ignored
TABLE_LIMIT_DB = 24.0
MIN_TABLE_NOTES = 3
PERCEPTUAL_EARLY_WINDOW = 100  # ~25 parameters: a window of 30 stopped studies that were still improving
MIX_TOP_RANGE = (2500.0, 10000.0)
RANK_FALL_RANGE = (0.0, 3.0)


@dataclass
class PerceptualSummary:
    """Current vs fitted voicing under the perceptual metrics (per split: ``primary``, ``secondary``) and the guards."""

    current: dict[str, dict[str, float]]
    fitted: dict[str, dict[str, float]]
    real_vs_real: float
    real_vs_static: float
    noise_excess_db: float
    wins: bool


def wins(current: dict[str, dict[str, float]], fitted: dict[str, dict[str, float]], split: str) -> bool:
    """The fitted voicing beats the current one on both metrics of ``split``."""
    return all(fitted[split][m] < current[split][m] for m in ("primary", "secondary"))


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
    fixed_gain_sc: dict[int, float] = field(default_factory=dict)  # SC with one gain for the whole type
    level_db: dict[int, float] = field(default_factory=dict)  # per-note level of the recording vs the type gain
    perceptual: PerceptualSummary | None = None
    mix: tuple[float, float] | None = None  # (MIX_TOP_HZ, RANK_FALL_DB) of a perceptual mixture fit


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
        self.mix_layout = None
        if voice_type == "mixture":
            from tools.voice_fit.mixture_fit import read_layout
            self.mix_layout = read_layout(Path(root) / "mixture")
        self.refs = {s.midi: avg_spectrum(steady_signal(s)[: int(REF_S * s.rate)], s.rate, analysis_f0(s)) for s in samples}

    mix: tuple[float, float] | None = None  # (MIX_TOP_HZ, RANK_FALL_DB) for the mixture stage

    def synth(self, candidate: TypeVoicing, samples) -> dict[int, np.ndarray]:
        def one(s):
            if self.mix is None:
                return render_note(s, candidate, HOLD_S, self.mix_layout)
            with mixture_installed(*self.mix):
                return render_note(s, candidate, HOLD_S, self.mix_layout)
        return {s.midi: avg_spectrum(one(s), s.rate, analysis_f0(s)) for s in samples}

    def gain(self, syn: dict[int, np.ndarray]) -> float:
        """One gain (dB) for the type: the median of the per-note gains."""
        return float(np.median(list(self.note_gains(syn).values())))

    def note_gains(self, syn: dict[int, np.ndarray]) -> dict[int, float]:
        return {m: fit_gain([self.refs[m]], [y]) for m, y in syn.items()}

    def train_score(self, candidate: TypeVoicing) -> tuple[float, float]:
        """Mean objective over the training notes, each with its own gain (shape only)."""
        syn = self.synth(candidate, self.train)
        gains = self.note_gains(syn)
        score = float(np.mean([objective(self.refs[m], 10.0 ** (gains[m] / 20.0) * y) for m, y in syn.items()]))
        return score, float(np.median(list(gains.values())))

    def shape_only(self, candidate: TypeVoicing) -> dict[int, float]:
        """SC with one gain for the whole type: recording level differences count as error."""
        syn = self.synth(candidate, self.train + self.held)
        g = 10.0 ** (self.gain({m: syn[m] for m in (s.midi for s in self.train)}) / 20.0)
        return {m: spectral_convergence(self.refs[m], g * y) for m, y in syn.items()}

    def table_update(self, candidate: TypeVoicing) -> tuple[float, ...]:
        """``candidate``'s harmonic table plus the median dB gap (reference over synth) per harmonic."""
        syn = self.synth(candidate, self.train)
        gains = {m: 10.0 ** (v / 20.0) for m, v in self.note_gains(syn).items()}
        old = candidate.params.harmonic_db or (0.0,) * HARMONICS
        out = []
        for n in range(HARMONICS):
            gaps = []
            for m, y in syn.items():
                ref, scaled = self.refs[m], gains[m] * y
                floor = TABLE_FLOOR * max(ref.max(), scaled.max())
                if ref[n] > floor and scaled[n] > floor:
                    gaps.append(20.0 * np.log10(ref[n] / scaled[n]))
            step = float(np.median(gaps)) if len(gaps) >= MIN_TABLE_NOTES else 0.0
            out.append(float(np.clip(old[n] + step, -TABLE_LIMIT_DB, TABLE_LIMIT_DB)))
        return tuple(out)

    def cutoff_curve(self, candidate: TypeVoicing, passes: int = 2) -> tuple[float, ...]:
        """Cutoff knots (Hz, at ``LEVEL_KNOTS``) by coordinate search on the training notes.

        The low-pass only scales harmonic amplitudes, so it is applied to the candidate's own
        (curve-free) spectra instead of re-rendering; each note keeps its own gain.
        """
        base = dataclasses.replace(candidate, params=dataclasses.replace(candidate.params, cutoff_curve_hz=()))
        syn = self.synth(base, self.train)
        h = np.arange(1, HARMONICS + 1)
        freqs = {s.midi: h * analysis_f0(s) for s in self.train}
        knots_arr = np.array(LEVEL_KNOTS, dtype=float)

        def score(log_fc: np.ndarray) -> float:
            out = []
            for s in self.train:
                fc = 10.0 ** np.interp(s.midi, knots_arr, log_fc)
                y = syn[s.midi] / np.sqrt(1.0 + (freqs[s.midi] / fc) ** 4)
                out.append(objective(self.refs[s.midi], 10.0 ** (fit_gain([self.refs[s.midi]], [y]) / 20.0) * y))
            return float(np.mean(out))

        grid = np.linspace(np.log10(CUTOFF_MIN_HZ), np.log10(CUTOFF_MAX_HZ), 24)
        log_fc = np.full(len(LEVEL_KNOTS), np.log10(CUTOFF_MAX_HZ))
        for _ in range(passes):
            for i in range(len(LEVEL_KNOTS)):
                log_fc[i] = min(grid, key=lambda x: score(np.where(np.arange(len(LEVEL_KNOTS)) == i, x, log_fc)))
        return tuple(round(float(10.0 ** v)) for v in log_fc)

    def level_curve(self, levels: dict[int, float]) -> tuple[float, ...]:
        """Smooth level curve (dB at the knots, mean 0) from the training notes' levels: triangular means over +-12 semitones."""
        notes = np.array([s.midi for s in self.train], dtype=float)
        values = np.array([levels[s.midi] for s in self.train])
        knots = np.full(len(LEVEL_KNOTS), np.nan)
        for i, k in enumerate(LEVEL_KNOTS):
            w = np.clip(1.0 - np.abs(notes - k) / 12.0, 0.0, None)
            if w.sum() > 0:
                knots[i] = float((w * values).sum() / w.sum())
        good = ~np.isnan(knots)
        if not good.any():
            return ()
        knots = np.interp(LEVEL_KNOTS, np.array(LEVEL_KNOTS)[good], knots[good])
        return tuple(round(float(v), 1) for v in knots - knots.mean())

    def final(self, candidate: TypeVoicing) -> tuple[dict[int, float], dict[int, float], float, dict[int, float]]:
        """(train SC, hold-out SC, type gain dB, per-note level dB re the type gain); one gain per note."""
        syn_train = self.synth(candidate, self.train)
        syn_held = self.synth(candidate, self.held)
        gains = {**self.note_gains(syn_train), **self.note_gains(syn_held)}
        type_gain = float(np.median([gains[s.midi] for s in self.train]))

        def sc(syn):
            return {m: spectral_convergence(self.refs[m], 10.0 ** (gains[m] / 20.0) * y) for m, y in syn.items()}
        return sc(syn_train), sc(syn_held), type_gain, {m: g - type_gain for m, g in gains.items()}


def _storage(url: str):
    """SQLite storage that waits (60 s) for the lock instead of failing when workers collide."""
    import optuna
    return optuna.storages.RDBStorage(url, engine_kwargs={"connect_args": {"timeout": 60}})


def _start_params(kind: str, voice_type: str, params: SpectrumParams) -> dict[str, float]:
    """Study parameters that reproduce the current voicing (plus the current mixture constants)."""
    start = baseline_params(voice_type, dataclasses.replace(VOICINGS[voice_type], params=params))
    if kind == "perceptual-mixture":
        start["mix_top_hz"] = min(max(mixture_module.MIX_TOP_HZ, MIX_TOP_RANGE[0]), MIX_TOP_RANGE[1])
        start["rank_fall_db"] = min(max(mixture_module.RANK_FALL_DB, RANK_FALL_RANGE[0]), RANK_FALL_RANGE[1])
    return start


LEAD_WAIT_S = 900.0


def _worker(kind: str, root: str, voice_type: str, name: str, storage: str, seed: int, trials: int,
            params: SpectrumParams, lead: bool = False) -> None:
    import optuna
    optuna.logging.set_verbosity(optuna.logging.WARNING)
    base = dataclasses.replace(VOICINGS[voice_type], params=params)
    if kind in ("perceptual", "perceptual-mixture"):
        perceptual = PerceptualEvaluator(Path(root), voice_type)

        def run(trial):
            if kind == "perceptual-mixture":
                perceptual.mix = (trial.suggest_float("mix_top_hz", *MIX_TOP_RANGE),
                                  trial.suggest_float("rank_fall_db", *RANK_FALL_RANGE))
            return perceptual.objective(suggest_perceptual(trial, voice_type, base))
        stop = EarlyStop(window=PERCEPTUAL_EARLY_WINDOW)
    elif kind in ("steady", "mixture"):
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
    study = optuna.load_study(study_name=name, storage=_storage(storage), sampler=sampler)
    if kind in ("perceptual", "perceptual-mixture"):
        # The study starts from the current voicing, so it can only improve on it. One worker runs that trial first;
        # the others wait until it is running, because two workers taking one waiting trial collide in the database.
        if lead:
            study.enqueue_trial(_start_params(kind, voice_type, params))
            first = study.ask()
            study.tell(first, run(first))
        else:
            deadline = time.monotonic() + LEAD_WAIT_S
            while time.monotonic() < deadline and all(
                    t.state == optuna.trial.TrialState.WAITING for t in study.get_trials(deepcopy=False)):
                time.sleep(0.5)
    study.optimize(run, callbacks=[
        optuna.study.MaxTrialsCallback(trials, states=(optuna.trial.TrialState.COMPLETE,)), stop])


def _run_study(kind: str, root: Path, voice_type: str, trials: int, jobs: int, out: Path, seed: int,
               params: SpectrumParams, tag: str = ""):
    import optuna
    optuna.logging.set_verbosity(optuna.logging.WARNING)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    name = f"{voice_type}-{kind}{tag}"
    db = out / (name + ".db")
    for n in range(100):  # every run starts a fresh study: old trials belong to other data or constants
        try:
            db.unlink(missing_ok=True)
            break
        except PermissionError:  # a study object of an earlier run still holds the file
            db = out / f"{name}-{n + 2}.db"
    storage = f"sqlite:///{db.as_posix()}"
    optuna.create_study(study_name=name, storage=_storage(storage), direction="minimize")
    args = [(kind, str(root), voice_type, name, storage, seed + i, trials, params, i == 0) for i in range(max(1, jobs))]
    if jobs <= 1:
        _worker(*args[0])
    else:
        with mp.get_context("spawn").Pool(jobs) as pool:
            pool.starmap(_worker, args)
    return optuna.load_study(study_name=name, storage=_storage(storage))


def _score(result_train: dict[int, float], held: dict[int, float]) -> float:
    pool = held or result_train
    return float(np.mean(list(pool.values())))


def fit_type(samples_root: Path, voice_type: str, trials: int, jobs: int, out: Path, seed: int = 1,
             table: bool = True, cutoff: bool = False) -> FitResult:
    """Smooth fit; then (``table``) a per-harmonic correction table and a refit around it.

    The table is kept only when it lowers the hold-out SC (the training SC without hold-out notes).
    ``cutoff``: also fit a per-register low-pass curve (`cutoff_curve_hz`), kept under the same rule.
    """
    import optuna
    base = VOICINGS[voice_type]
    evaluator = Evaluator(Path(samples_root), voice_type)

    def best_of(study, start: TypeVoicing) -> TypeVoicing:
        return suggest(optuna.trial.FixedTrial(study.best_trial.params), voice_type, start)

    study = _run_study("steady", samples_root, voice_type, trials, jobs, out, seed, base.params)
    best = best_of(study, base)
    train, held, gain_db, levels = evaluator.final(best)
    done = len([t for t in study.trials if t.state == optuna.trial.TrialState.COMPLETE])
    if table:
        cand = dataclasses.replace(best, params=dataclasses.replace(best.params, harmonic_db=evaluator.table_update(best)))
        study2 = _run_study("steady", samples_root, voice_type, max(10, trials // 2), jobs, out, seed + 100,
                            cand.params, tag="-table")
        refit = best_of(study2, cand)
        refit = dataclasses.replace(refit, params=dataclasses.replace(refit.params, harmonic_db=evaluator.table_update(refit)))
        t2, h2, g2, l2 = evaluator.final(refit)
        done += len([t for t in study2.trials if t.state == optuna.trial.TrialState.COMPLETE])
        if _score(t2, h2) < _score(train, held):
            best, train, held, gain_db, levels = refit, t2, h2, g2, l2
    if cutoff:
        cand = dataclasses.replace(best, params=dataclasses.replace(best.params, cutoff_curve_hz=evaluator.cutoff_curve(best)))
        t2, h2, g2, l2 = evaluator.final(cand)
        if _score(t2, h2) < _score(train, held):
            best, train, held, gain_db, levels = cand, t2, h2, g2, l2
    curve = evaluator.level_curve(levels)
    best = dataclasses.replace(best, params=dataclasses.replace(best.params, level_curve_db=curve))
    mean_train = float(np.mean(list(train.values())))
    mean_held = float(np.mean(list(held.values()))) if held else mean_train
    plateau = mean_held > PLATEAU_HOLDOUT_SC or mean_held - mean_train > PLATEAU_GAP
    return FitResult(train, held, best, gain_db, plateau, voice_type, done, evaluator.skipped,
                     evaluator.shape_only(best), levels)


def fit_perceptual(samples_root: Path, voice_type: str, trials: int, jobs: int, out: Path, seed: int = 1,
                   table: bool = True, mixture_stage: bool = False) -> FitResult:
    """Fit spectrum, noise, drift, detune, jitter and the low-pass curve against the perceptual metric.

    The harmonic table is kept only if it lowers the hold-out score; the level curve is set as in `fit_type`.
    A fit that does not beat the current voicing on both hold-out metrics returns the current voicing.
    ``mixture_stage`` also searches ``MIX_TOP_HZ`` and ``RANK_FALL_DB`` (returned in ``FitResult.mix``).
    """
    import optuna
    root = Path(samples_root)
    base = VOICINGS[voice_type]
    evaluator = PerceptualEvaluator(root, voice_type)
    split = "held" if evaluator.knots("held") else "train"
    kind = "perceptual-mixture" if mixture_stage else "perceptual"
    study = _run_study(kind, root, voice_type, trials, jobs, out, seed, base.params)
    current_mix = (mixture_module.MIX_TOP_HZ, mixture_module.RANK_FALL_DB) if mixture_stage else None
    fitted_mix = ((study.best_trial.params["mix_top_hz"], study.best_trial.params["rank_fall_db"])
                  if mixture_stage else None)
    done = len([t for t in study.trials if t.state == optuna.trial.TrialState.COMPLETE])
    best = suggest_perceptual(optuna.trial.FixedTrial(study.best_trial.params), voice_type, base)
    old = Evaluator(root, voice_type, holdout=PERCEPTUAL_HOLDOUT)
    evaluator.mix = old.mix = fitted_mix
    if table:
        cand = dataclasses.replace(best, params=dataclasses.replace(best.params, harmonic_db=old.table_update(best)))
        if evaluator.score(cand, split) < evaluator.score(best, split):
            best = cand
    train, held, gain_db, levels = old.final(best)
    best = dataclasses.replace(best, params=dataclasses.replace(best.params, level_curve_db=old.level_curve(levels)))
    splits = ("train", "held") if split == "held" else ("train",)
    evaluator.mix = current_mix
    current = {sp: evaluator.scores(base, sp) for sp in splits}
    evaluator.mix = fitted_mix
    fitted = {sp: evaluator.scores(best, sp) for sp in splits}
    real, dead = static_check(evaluator)
    won = wins(current, fitted, split)
    summary = PerceptualSummary(current, fitted, real, dead, fitted[split]["noise_excess_db"], won)
    return FitResult(train, held, best if won else base, gain_db, False, voice_type, done, evaluator_skipped(old),
                     old.shape_only(best), levels, summary, fitted_mix if won else current_mix)


def evaluator_skipped(evaluator: Evaluator) -> dict[int, str]:
    return dict(evaluator.skipped)


def fit_attack(samples_root: Path, voice_type: str, steady: TypeVoicing, trials: int, jobs: int,
               out: Path, seed: int = 1) -> TypeVoicing:
    """Fit the attack constants with the steady spectrum of ``steady`` frozen."""
    import optuna
    base = dataclasses.replace(VOICINGS[voice_type], params=steady.params)
    study = _run_study("attack", samples_root, voice_type, trials, jobs, out, seed, steady.params)
    return suggest_attack(optuna.trial.FixedTrial(study.best_trial.params), base)
