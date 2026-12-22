"""Find where a mixture's rank set shifts (breaks) and the ranks of each segment.

Pipeline: strength_map (notes x harmonics, dB) -> segment (change points) -> segment_ranks
(NNLS over integer-harmonic combs). Offline tool, numpy and scipy only.
"""
from __future__ import annotations

import ast
import difflib
import json
import re
import warnings
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
from scipy.optimize import nnls

from tools.dev import render_synth
from tools.voice_fit import metric, render

HARMONICS = 32
TAPER_FRACTION = 0.4  # harmonics above this fraction of the sample rate are not read
FLOOR = 1e-9
NOISE_FLOOR = 1.0  # dB rms per harmonic assumed even for noise-free input


def strength_map(samples) -> tuple[np.ndarray, np.ndarray]:
    """(notes ascending, dB map (n, 32)): harmonics of the 8' key, 0 dB = the note's strongest.

    Harmonics above ``TAPER_FRACTION`` of the sample rate are NaN.
    """
    ordered = sorted(samples, key=lambda s: s.midi)
    notes = np.array([s.midi for s in ordered], dtype=int)
    rows = np.full((len(ordered), HARMONICS), np.nan)
    for i, s in enumerate(ordered):
        key = render.analysis_f0(s)
        amps = metric.avg_spectrum(s.mono[s.steady], s.rate, key, HARMONICS)
        valid = np.arange(1, HARMONICS + 1) * key <= TAPER_FRACTION * s.rate
        db = 20.0 * np.log10(np.maximum(amps, FLOOR) / max(amps[valid].max(), FLOOR))
        rows[i, valid] = db[valid]
    return notes, rows


def _centered(dbmap: np.ndarray) -> np.ndarray:
    return dbmap - np.nanmean(dbmap, axis=1, keepdims=True)


def _median(rows: np.ndarray) -> np.ndarray:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # columns above the taper in every row
        return np.nanmedian(rows, axis=0)


def _cost(rows: np.ndarray) -> float:
    """Squared distance of each row to the segment's per-harmonic median profile."""
    profile = _median(rows)
    diff = rows - profile
    return float(np.nansum(diff * diff))


def default_penalty(rows: np.ndarray) -> float:
    """2 x the per-row noise energy x log(n rows) (BIC-like).

    Noise energy is half the median squared distance between adjacent level-removed rows:
    neighbours in one segment differ by noise only, and the few breaks do not move a median.
    Floored at 1 dB rms per harmonic so noise-free input does not split on rounding.
    """
    if len(rows) < 2:
        return 0.0
    step = np.nansum((rows[1:] - rows[:-1]) ** 2, axis=1)
    noise = max(float(np.median(step)), NOISE_FLOOR * 2.0 * HARMONICS)
    return 2.0 * 0.5 * noise * float(np.log(max(len(rows), 2)))


def segment(notes: np.ndarray, dbmap: np.ndarray, min_len: int = 6,
            penalty: float | None = None) -> list[tuple[int, int]]:
    """Split the notes into segments of one rank set: [(first note, last note), ...].

    Dynamic programming over row positions; segment cost = squared distance of the
    level-removed rows to the segment's median profile; each extra segment costs ``penalty``
    (default ``default_penalty``, from adjacent-row noise). Segments hold at least ``min_len`` rows (notes present).
    """
    rows = _centered(np.asarray(dbmap, dtype=float))
    n = len(rows)
    if n == 0:
        raise ValueError("no samples to segment")
    if penalty is None:
        penalty = default_penalty(rows)
    if n < 2 * min_len:
        return [(int(notes[0]), int(notes[-1]))]
    best = [0.0] + [np.inf] * n
    back = [0] * (n + 1)
    for j in range(min_len, n + 1):
        for i in range(0, j - min_len + 1):
            if i != 0 and i < min_len:
                continue
            c = best[i] + _cost(rows[i:j]) + (penalty if i else 0.0)
            if c < best[j]:
                best[j], back[j] = c, i
    cuts, j = [], n
    while j > 0:
        cuts.append((back[j], j))
        j = back[j]
    return [(int(notes[a]), int(notes[b - 1])) for a, b in reversed(cuts)]


@dataclass(frozen=True)
class Segment:
    first: int
    last: int
    ranks: tuple[int, ...]  # harmonic numbers of the 8' key


def segment_ranks(notes: np.ndarray, dbmap: np.ndarray, span: tuple[int, int],
                  max_rank: int = HARMONICS, keep: float = 0.25,
                  count: int | None = None) -> tuple[int, ...]:
    """Ranks of one segment: NNLS of its pooled median power profile over rank combs.

    A rank r is a comb on harmonics h = r, 2r, ... with power weight (h/r)**-3. Ranks whose
    amplitude is at least ``keep`` of the strongest are returned, sorted; with ``count`` the
    consecutive ladder run of ``count`` ranks with the most amplitude (``snap_to_ladder``).
    """
    mask = (notes >= span[0]) & (notes <= span[1])
    profile = _median(np.asarray(dbmap)[mask])
    valid = ~np.isnan(profile)
    power = 10.0 ** (profile / 10.0)
    cols = []
    for r in range(1, max_rank + 1):
        col = np.zeros(HARMONICS)
        for h in range(r, HARMONICS + 1, r):
            col[h - 1] = (h / r) ** -3.0
        cols.append(col)
    a = np.stack(cols, axis=1)
    x, _ = nnls(a[valid], power[valid])
    amp = np.sqrt(x)
    if amp.max() <= 0:
        return ()
    if count:
        return snap_to_ladder({r: float(v) for r, v in zip(range(1, max_rank + 1), amp)}, count)
    return tuple(r for r, v in zip(range(1, max_rank + 1), amp) if v >= keep * amp.max())


def snap_to_ladder(amps: dict[int, float], count: int) -> tuple[int, ...]:
    """The run of ``count`` consecutive ``mixture.LADDER`` entries holding the most amplitude.

    The rank combs overlap (h12 is also a harmonic of ranks 4 and 6), so single amplitudes
    are ambiguous; a consecutive run is what the engine plays and what real stops are built from.
    """
    from sound.synth.mixture import LADDER
    count = max(1, min(count, len(LADDER)))
    runs = [LADDER[i:i + count] for i in range(len(LADDER) - count + 1)]
    return max(runs, key=lambda run: sum(amps.get(r, 0.0) for r in run))


def detect(samples, min_len: int = 6, penalty: float | None = None,
           count: int | None = None) -> list[Segment]:
    """Strength map -> segments -> ranks, for one stop's samples."""
    notes, dbmap = strength_map(samples)
    out: list[Segment] = []
    for a, b in segment(notes, dbmap, min_len, penalty):
        ranks = segment_ranks(notes, dbmap, (a, b), count=count)
        if out and out[-1].ranks == ranks:
            out[-1] = Segment(out[-1].first, b, ranks)  # same rank set: not a break
        else:
            out.append(Segment(a, b, ranks))
    return out


MIXTURE_REPO_PATH = "sound/synth/mixture.py"
_BREAKS_LINE = re.compile(r"^BREAKS: dict\[.*\] = (\{.*\})\r?$", re.M)
BREAKS_ANNOTATION = "dict[tuple[int, int], tuple[tuple[int, tuple[float, ...]], ...]]"


def layout_key(footage, count: int) -> tuple[int, int]:
    """Table key of a stop: (``mixture.base_index`` of its lowest rank's footage, rank count)."""
    from sound.synth import mixture
    return mixture.base_index(footage), int(count)


def patched_mixture_source(old: str, segments: list[Segment], key: tuple[int, int]) -> str:
    """``old`` with the ``BREAKS`` entry of ``key`` set to ``segments``; other layouts are kept."""
    match = _BREAKS_LINE.search(old)
    if not match or len(_BREAKS_LINE.findall(old)) != 1:
        raise ValueError("mixture.py has no single BREAKS line to replace")
    table = dict(ast.literal_eval(match.group(1)))
    table[key] = tuple((s.first, tuple(s.ranks)) for s in segments)
    body = ", ".join(f"{k}: (" + ", ".join(f"({n}, {r})" for n, r in v) + ",)" for k, v in sorted(table.items()))
    return old[:match.start()] + f"BREAKS: {BREAKS_ANNOTATION} = {{{body}}}" + old[match.end():]


def write_breaks(segments: list[Segment], out: Path) -> Path:
    path = Path(out) / "mixture-breaks.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps([asdict(s) for s in segments], indent=1), encoding="utf-8")
    return path


def write_breaks_patch(segments: list[Segment], out: Path, key: tuple[int, int],
                       mixture_file: Path | None = None) -> Path:
    """``<out>/mixture-breaks.patch``: unified diff of mixture.py, ``git apply`` from the repo root."""
    mixture_file = mixture_file or render_synth.VOICING_FILE.with_name("mixture.py")
    with open(mixture_file, newline="", encoding="utf-8") as f:
        old = f.read()
    new = patched_mixture_source(old, segments, key)
    diff = difflib.unified_diff(old.splitlines(keepends=True), new.splitlines(keepends=True),
                                f"a/{MIXTURE_REPO_PATH}", f"b/{MIXTURE_REPO_PATH}")
    path = Path(out) / "mixture-breaks.patch"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        f.write("".join(diff))
    return path


def compare_with_formula(segments: list[Segment], footage=None) -> list[str]:
    """One line per segment: detected ranks against the formula's at the segment's first note."""
    from sound.synth import mixture
    from tools.voice_fit.render import formula_only
    with formula_only():
        return [f"{s.first}-{s.last}: ranks {s.ranks}; formula "
                f"{mixture.composition(s.first, footage, len(s.ranks))}" for s in segments]
